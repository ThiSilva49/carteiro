"""Destinos de mentira para ver o Carteiro trabalhando sem montar outro sistema."""

import asyncio
from collections import Counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException

from .api import Configuracao, Pool, exigir_chave
from .assinatura import gerar_segredo
from .modelos import NovoEvento
from .publicacao import publicar

rotas_demo = APIRouter(include_in_schema=False)

DESTINOS = {
    "Loja (sempre responde)": "ok",
    "Estoque (falha duas vezes e volta)": "instavel",
    "Sistema antigo (fora do ar)": "fora",
}
EVENTOS = [
    ("pedido.criado", {"pedido": 1042, "total": 8990}),
    ("pedido.pago", {"pedido": 1042, "forma": "pix"}),
    ("pedido.enviado", {"pedido": 1042, "transportadora": "Rápida"}),
]

recebidas: Counter[str] = Counter()


@rotas_demo.post("/api/demo", status_code=202, dependencies=[Depends(exigir_chave)])
async def carregar_demo(pool: Pool, config: Configuracao) -> dict[str, int]:
    async with pool.connection() as con:
        for nome, modo in DESTINOS.items():
            url = f"http://127.0.0.1:{config.porta}/demo/{modo}"
            await con.execute(
                """
                insert into destinos (nome, url, segredo) select %s, %s, %s
                where not exists (select 1 from destinos where url = %s)
                """,
                (nome, url, gerar_segredo(), url),
            )
    for tipo, dados in EVENTOS:
        await publicar(pool, NovoEvento(tipo=tipo, dados=dados))
    return {"eventos": len(EVENTOS)}


@rotas_demo.post("/demo/{modo}")
async def receber(
    modo: Literal["ok", "instavel", "fora"], webhook_id: Annotated[str, Header()]
) -> dict[str, bool]:
    await asyncio.sleep(0.05)
    if modo == "fora":
        raise HTTPException(503, "Em manutenção")
    if modo == "instavel":
        recebidas[webhook_id] += 1
        if recebidas[webhook_id] <= 2:
            raise HTTPException(500, "Erro interno")
    return {"recebido": True}
