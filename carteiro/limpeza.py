"""Apaga eventos antigos para o banco não crescer para sempre."""

import asyncio
import logging

from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("carteiro")

LOTE = 1000
INTERVALO_S = 60 * 60


async def limpar(pool: AsyncConnectionPool, dias: int) -> int:
    """Apaga um lote de eventos com mais de `dias` dias e devolve quantos foram.

    Evento com entrega ainda na fila fica, por mais antigo que seja: o destino pode
    estar pausado, e apagar seria perder a entrega sem avisar ninguém.
    """
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            select v.id from eventos v
            where v.criado_em < now() - make_interval(days => %s)
              and not exists (
                select 1 from entregas e where e.evento_id = v.id and e.situacao = 'pendente'
              )
            order by v.criado_em limit %s
            for update of v skip locked
            """,
            (dias, LOTE),
        )
        ids = [linha["id"] for linha in await cursor.fetchall()]

        # Trava as entregas e confere de novo: alguém pode ter clicado em Reenviar agora.
        cursor = await con.execute(
            "select evento_id, situacao from entregas where evento_id = any(%s) for update", (ids,)
        )
        reabertos = {e["evento_id"] for e in await cursor.fetchall() if e["situacao"] == "pendente"}
        ids = [id for id in ids if id not in reabertos]

        await con.execute(
            """
            delete from tentativas
            where entrega_id in (select id from entregas where evento_id = any(%s))
            """,
            (ids,),
        )
        await con.execute("delete from entregas where evento_id = any(%s)", (ids,))
        await con.execute("delete from eventos where id = any(%s)", (ids,))
        return len(ids)


async def limpar_sempre(pool: AsyncConnectionPool, dias: int) -> None:
    while True:
        try:
            while apagados := await limpar(pool, dias):
                log.info("Limpeza: %d eventos antigos apagados", apagados)
        except Exception:
            log.exception("Falha na limpeza; tentando de novo mais tarde")
        await asyncio.sleep(INTERVALO_S)
