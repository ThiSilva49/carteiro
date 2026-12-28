import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg_pool import AsyncConnectionPool

from .assinatura import gerar_segredo
from .config import Config
from .modelos import (
    Destino,
    DestinoCriado,
    Entrega,
    EntregaDetalhada,
    EventoAceito,
    MudancaDestino,
    NovoDestino,
    NovoEvento,
    ReenvioEmLote,
    Resumo,
    Situacao,
    aponta_para_ip_interno,
)
from .publicacao import publicar

esquema_bearer = HTTPBearer(auto_error=False, description="Valor de CARTEIRO_CHAVE_API")


def obter_config(request: Request) -> Config:
    return request.app.state.config


def obter_pool(request: Request) -> AsyncConnectionPool:
    return request.app.state.pool


Configuracao = Annotated[Config, Depends(obter_config)]
Pool = Annotated[AsyncConnectionPool, Depends(obter_pool)]


def exigir_chave(
    config: Configuracao,
    credencial: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> None:
    informada = credencial.credentials if credencial else ""
    # compare_digest leva o mesmo tempo acertando ou errando, e não dá pistas da chave.
    if not secrets.compare_digest(informada.encode(), config.chave_api.encode()):
        raise HTTPException(401, "Chave de API ausente ou incorreta")


rotas = APIRouter(prefix="/api", dependencies=[Depends(exigir_chave)])


@rotas.post("/destinos", status_code=201, tags=["Destinos"])
async def criar_destino(novo: NovoDestino, pool: Pool, config: Configuracao) -> DestinoCriado:
    if not config.permitir_rede_interna and aponta_para_ip_interno(novo.url):
        raise HTTPException(422, "O endereço precisa ser público")
    async with pool.connection() as con:
        cursor = await con.execute(
            "insert into destinos (nome, url, tipos, segredo) values (%s, %s, %s, %s) returning *",
            (novo.nome, novo.url, novo.tipos, gerar_segredo()),
        )
        return await cursor.fetchone()


@rotas.get("/destinos", tags=["Destinos"])
async def listar_destinos(pool: Pool) -> list[Destino]:
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            select d.*, (
              select count(*) from entregas e where e.destino_id = d.id and e.situacao = 'falhou'
            ) as falhas
            from destinos d order by d.criado_em, d.nome
            """
        )
        return await cursor.fetchall()


@rotas.patch("/destinos/{id}", tags=["Destinos"])
async def mudar_destino(id: UUID, mudanca: MudancaDestino, pool: Pool) -> Destino:
    """Pausa ou reativa. Com o destino pausado, as entregas dele esperam na fila."""
    async with pool.connection() as con:
        cursor = await con.execute(
            "update destinos set ativo = %s where id = %s returning *", (mudanca.ativo, id)
        )
        destino = await cursor.fetchone()
    if destino is None:
        raise HTTPException(404, "Destino não encontrado")
    return destino


@rotas.post("/destinos/{id}/segredo", tags=["Destinos"])
async def trocar_segredo(id: UUID, pool: Pool) -> DestinoCriado:
    """Gera outro segredo. Por 24 horas as entregas saem assinadas com o novo e com o
    anterior, para quem recebe trocar sem recusar nenhuma."""
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            update destinos
            set segredo = %s, segredo_anterior = segredo,
                segredo_anterior_ate = now() + interval '24 hours'
            where id = %s returning *
            """,
            (gerar_segredo(), id),
        )
        destino = await cursor.fetchone()
    if destino is None:
        raise HTTPException(404, "Destino não encontrado")
    return destino


@rotas.post("/destinos/{id}/reenviar", status_code=202, tags=["Destinos"])
async def reenviar_falhas(id: UUID, pool: Pool) -> ReenvioEmLote:
    """Dá mais uma tentativa a tudo o que falhou neste destino, útil depois de uma queda."""
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            update entregas set situacao = 'pendente', proxima_em = now(), concluida_em = null
            where destino_id = %s and situacao = 'falhou'
            """,
            (id,),
        )
    return ReenvioEmLote(entregas=cursor.rowcount)


@rotas.post(
    "/eventos",
    status_code=202,
    tags=["Eventos"],
    responses={
        200: {"model": EventoAceito, "description": "Já recebido antes com a mesma chave"},
        409: {"description": "Chave de idempotência já usada com outro conteúdo"},
    },
)
async def publicar_evento(
    novo: NovoEvento,
    pool: Pool,
    response: Response,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> EventoAceito:
    """Grava o evento e cria uma entrega para cada destino interessado."""
    aceito = await publicar(pool, novo, idempotency_key)
    if aceito.repetido:
        response.status_code = 200
    return aceito


COLUNAS_ENTREGA = """
  e.id, e.evento_id, v.tipo, d.nome as destino, e.situacao, e.tentativas,
  case when e.situacao = 'pendente' then e.proxima_em end as proxima_em,
  e.criado_em, e.concluida_em,
  case when e.situacao <> 'entregue' then (
    select coalesce(t.erro, 'HTTP ' || t.status_http)
    from tentativas t where t.entrega_id = e.id order by t.numero desc limit 1
  ) end as ultimo_problema
"""
ORIGEM_ENTREGA = """
  from entregas e
  join eventos v on v.id = e.evento_id
  join destinos d on d.id = e.destino_id
"""


@rotas.get("/entregas", tags=["Entregas"])
async def listar_entregas(
    pool: Pool,
    situacao: Situacao | None = None,
    limite: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Entrega]:
    """Mais recentes primeiro."""
    async with pool.connection() as con:
        cursor = await con.execute(
            f"""
            select {COLUNAS_ENTREGA} {ORIGEM_ENTREGA}
            where %(situacao)s::text is null or e.situacao = %(situacao)s
            order by e.criado_em desc, e.id limit %(limite)s
            """,
            {"situacao": situacao, "limite": limite},
        )
        return await cursor.fetchall()


@rotas.get("/entregas/{id}", tags=["Entregas"])
async def detalhar_entrega(id: UUID, pool: Pool) -> EntregaDetalhada:
    async with pool.connection() as con:
        cursor = await con.execute(
            f"select {COLUNAS_ENTREGA}, d.url, v.dados {ORIGEM_ENTREGA} where e.id = %s",
            (id,),
        )
        entrega = await cursor.fetchone()
        if entrega is None:
            raise HTTPException(404, "Entrega não encontrada")
        cursor = await con.execute(
            "select * from tentativas where entrega_id = %s order by numero", (id,)
        )
        return {**entrega, "historico": await cursor.fetchall()}


@rotas.post("/entregas/{id}/reenviar", status_code=202, tags=["Entregas"])
async def reenviar(id: UUID, pool: Pool) -> dict[str, str]:
    """Dá mais uma tentativa a uma entrega que falhou de vez."""
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            update entregas set situacao = 'pendente', proxima_em = now(), concluida_em = null
            where id = %s and situacao = 'falhou'
            """,
            (id,),
        )
    if cursor.rowcount == 0:
        raise HTTPException(409, "Só dá para reenviar uma entrega que falhou")
    return {"situacao": "pendente"}


@rotas.get("/resumo", tags=["Entregas"])
async def resumir(pool: Pool, config: Configuracao) -> Resumo:
    async with pool.connection() as con:
        cursor = await con.execute(
            """
            select count(*) filter (where situacao = 'pendente') as pendentes,
                   count(*) filter (where situacao = 'entregue') as entregues,
                   count(*) filter (where situacao = 'falhou') as falhas,
                   count(*) filter (where situacao = 'entregue' and tentativas = 1) as de_primeira
            from entregas where criado_em > now() - interval '24 hours'
            """
        )
        return {**await cursor.fetchone(), "demo": config.demo}
