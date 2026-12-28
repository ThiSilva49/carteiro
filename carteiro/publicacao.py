import json
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from .modelos import EventoAceito, NovoEvento

LIMITE_CORPO = 256 * 1024


async def publicar(
    pool: AsyncConnectionPool, novo: NovoEvento, chave: str | None = None
) -> EventoAceito:
    id = uuid4()
    envelope = {"type": novo.tipo, "timestamp": datetime.now(UTC).isoformat(), "data": novo.dados}
    corpo = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    if len(corpo.encode()) > LIMITE_CORPO:
        raise HTTPException(413, "O evento passa de 256 KB")

    # Tudo em uma transação: ou ficam o evento e as entregas, ou não fica nada.
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            insert into eventos (id, tipo, dados, corpo, chave_idempotencia)
            values (%s, %s, %s, %s, %s)
            on conflict (chave_idempotencia) do nothing
            """,
            (id, novo.tipo, Jsonb(novo.dados), corpo, chave),
        )
        if cursor.rowcount == 0:
            return await _repetido(con, novo, chave)

        cursor = await con.execute(
            """
            insert into entregas (evento_id, destino_id)
            select %s, id from destinos where tipos = '{}' or %s = any(tipos)
            """,
            (id, novo.tipo),
        )
        return EventoAceito(id=id, entregas=cursor.rowcount, repetido=False)


async def _repetido(con, novo: NovoEvento, chave: str | None) -> EventoAceito:
    """Quem publicou não soube da resposta e mandou de novo: devolve a original."""
    cursor = await con.execute(
        """
        select v.id, v.tipo = %s and v.dados = %s as igual,
               (select count(*) from entregas where evento_id = v.id) as entregas
        from eventos v where v.chave_idempotencia = %s
        """,
        (novo.tipo, Jsonb(novo.dados), chave),
    )
    original = await cursor.fetchone()
    if not original["igual"]:
        raise HTTPException(409, "Esta Idempotency-Key já foi usada com outro conteúdo")
    return EventoAceito(id=original["id"], entregas=original["entregas"], repetido=True)
