import asyncio
import contextlib
from collections.abc import AsyncIterator
from importlib.resources import files

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import DataError

from .api import rotas
from .banco import criar_pool, criar_tabelas
from .config import Config
from .demo import rotas_demo
from .entregador import Entregador
from .limpeza import limpar_sempre


def criar_app(config: Config, *, com_entregador: bool = True) -> FastAPI:
    @contextlib.asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        async with criar_pool(config.banco) as pool:
            await criar_tabelas(pool)
            app.state.pool = pool
            tarefas = []
            if com_entregador:
                tarefas.append(asyncio.create_task(Entregador(pool, config).rodar()))
                if config.guardar_dias:
                    tarefas.append(asyncio.create_task(limpar_sempre(pool, config.guardar_dias)))
            yield
            for tarefa in tarefas:
                tarefa.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await tarefa

    app = FastAPI(
        title="Carteiro",
        description="Entrega webhooks com fila, novas tentativas, assinatura e rastreio.",
        version="1.0.0",
        lifespan=ciclo_de_vida,
    )
    app.state.config = config

    @app.get("/saude", include_in_schema=False)
    async def saude(request: Request) -> dict[str, str]:
        async with request.app.state.pool.connection() as con:
            await con.execute("select 1")
        return {"situacao": "ok"}

    @app.exception_handler(DataError)
    async def dado_invalido(_: Request, __: DataError) -> JSONResponse:
        # Ex.: o caractere nulo é válido em JSON, mas o PostgreSQL não guarda.
        return JSONResponse({"detail": "O banco não aceita algum dos caracteres"}, 422)

    app.include_router(rotas)
    if config.demo:
        app.include_router(rotas_demo)
    app.mount("/", StaticFiles(directory=str(files("carteiro") / "painel"), html=True))
    return app
