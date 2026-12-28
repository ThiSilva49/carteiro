import asyncio

import pytest

EVENTO = {"tipo": "pedido.pago", "dados": {"pedido": 7}}


async def test_exige_chave(api):
    for cabecalho in ({"Authorization": ""}, {"Authorization": "Bearer errada"}):
        assert (await api.get("/api/entregas", headers=cabecalho)).status_code == 401


async def test_segredo_so_aparece_no_cadastro(api):
    criado = await api.post("/api/destinos", json={"nome": "Loja", "url": "https://exemplo.com"})
    assert criado.status_code == 201
    assert criado.json()["segredo"].startswith("whsec_")
    assert "segredo" not in (await api.get("/api/destinos")).json()[0]


@pytest.mark.parametrize(
    "url", ["exemplo.com", "ftp://exemplo.com", "https://a:b@exemplo.com", "http://x:99999"]
)
async def test_recusa_url_invalida(api, url):
    resposta = await api.post("/api/destinos", json={"nome": "X", "url": url})
    assert resposta.status_code == 422


async def test_explica_tipo_invalido(api):
    resposta = await api.post("/api/eventos", json={"tipo": "Pedido Pago", "dados": {}})
    assert resposta.status_code == 422
    assert "pedido.pago" in resposta.json()["detail"][0]["msg"]


async def test_recusa_ip_interno_em_producao(api, config):
    config.permitir_rede_interna = False
    for url in ("http://localhost:5432", "http://169.254.169.254/", "http://[::1]/"):
        resposta = await api.post("/api/destinos", json={"nome": "X", "url": url})
        assert resposta.status_code == 422


async def test_cria_entrega_so_para_quem_assina_o_tipo(api):
    for nome, tipos in [("Tudo", []), ("Pagos", ["pedido.pago"]), ("Outro", ["conta.criada"])]:
        url = "https://exemplo.com"
        await api.post("/api/destinos", json={"nome": nome, "url": url, "tipos": tipos})
    assert (await api.post("/api/eventos", json=EVENTO)).json()["entregas"] == 2
    entregas = (await api.get("/api/entregas")).json()
    assert {e["destino"] for e in entregas} == {"Tudo", "Pagos"}


async def test_idempotencia_mesmo_com_pedidos_simultaneos(api):
    await api.post("/api/destinos", json={"nome": "Loja", "url": "https://exemplo.com"})
    chave = {"Idempotency-Key": "pedido-7"}
    respostas = await asyncio.gather(
        *(api.post("/api/eventos", json=EVENTO, headers=chave) for _ in range(5))
    )
    assert sorted(r.status_code for r in respostas) == [200, 200, 200, 200, 202]
    assert len({r.json()["id"] for r in respostas}) == 1
    assert len((await api.get("/api/entregas")).json()) == 1

    outro = {**EVENTO, "dados": {"pedido": 8}}
    assert (await api.post("/api/eventos", json=outro, headers=chave)).status_code == 409


async def test_recusa_evento_grande_ou_com_caractere_nulo(api):
    grande = {"tipo": "x", "dados": {"texto": "a" * 300_000}}
    assert (await api.post("/api/eventos", json=grande)).status_code == 413
    nulo = {"tipo": "x", "dados": {"texto": "\x00"}}
    assert (await api.post("/api/eventos", json=nulo)).status_code == 422


async def test_painel_e_saude_abrem_sem_chave(api):
    assert "Carteiro" in (await api.get("/", headers={"Authorization": ""})).text
    assert (await api.get("/saude", headers={"Authorization": ""})).json() == {"situacao": "ok"}
