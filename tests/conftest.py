import asyncio
import os
import sys

import httpx
import pytest

from carteiro.app import criar_app
from carteiro.banco import criar_pool, criar_tabelas
from carteiro.config import Config
from carteiro.entregador import Entregador

BANCO = os.environ.get(
    "BANCO_TESTE", "postgresql://carteiro:carteiro@localhost:5432/carteiro_teste"
)


if sys.platform == "win32":
    # O psycopg assíncrono não funciona no loop padrão do Windows.
    def pytest_asyncio_loop_factories(config, item):
        return {"selector": asyncio.SelectorEventLoop}


@pytest.fixture
def config() -> Config:
    return Config(
        _env_file=None,
        banco=BANCO,
        chave_api="chave-de-teste",
        permitir_rede_interna=True,
        max_tentativas=3,
        espera_base_s=0,
        tempo_limite_s=0.5,
    )


@pytest.fixture
async def pool(config):
    async with criar_pool(config.banco) as pool:
        await criar_tabelas(pool)
        async with pool.connection() as con:
            await con.execute("truncate destinos, eventos, entregas, tentativas")
        yield pool


@pytest.fixture
async def api(config, pool):
    """Cliente da API sem o entregador rodando: cada teste decide quando enviar."""
    app = criar_app(config, com_entregador=False)
    app.state.pool = pool
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://teste",
        headers={"Authorization": "Bearer chave-de-teste"},
    ) as cliente:
        yield cliente


@pytest.fixture
async def entregador(pool, config):
    entregador = Entregador(pool, config)
    yield entregador
    await entregador._cliente.aclose()


class Destino:
    """Servidor HTTP de verdade que responde o que o teste mandar."""

    def __init__(self):
        self.respostas: list[str] = []
        self.recebidas: list[tuple[dict[str, str], str]] = []
        self.atraso = 0.0

    async def atender(self, leitor, escritor):
        cabecalhos = {}
        await leitor.readline()
        while linha := (await leitor.readline()).decode().strip():
            nome, valor = linha.split(": ", 1)
            cabecalhos[nome.lower()] = valor
        corpo = await leitor.readexactly(int(cabecalhos["content-length"]))
        self.recebidas.append((cabecalhos, corpo.decode()))
        await asyncio.sleep(self.atraso)
        resposta = self.respostas.pop(0) if self.respostas else "200 OK"
        escritor.write(f"HTTP/1.1 {resposta}\r\nConnection: close\r\n\r\ncorpo".encode())
        await escritor.drain()
        escritor.close()


@pytest.fixture
async def destino():
    destino = Destino()
    servidor = await asyncio.start_server(destino.atender, "127.0.0.1", 0)
    destino.url = f"http://127.0.0.1:{servidor.sockets[0].getsockname()[1]}/webhook"
    yield destino
    servidor.close()
