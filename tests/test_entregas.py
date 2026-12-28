import asyncio

from standardwebhooks import Webhook

from carteiro.entregador import Entregador


async def preparar(api, url, tipos=()):
    destino = (
        await api.post("/api/destinos", json={"nome": "Loja", "url": url, "tipos": list(tipos)})
    ).json()
    evento = (
        await api.post("/api/eventos", json={"tipo": "pedido.pago", "dados": {"pedido": 7}})
    ).json()
    return destino, evento


async def rodada(entregador):
    """Envia tudo o que está pronto na fila, uma vez."""
    reservas = await entregador.reservar(10)
    await asyncio.gather(*(entregador.entregar(r) for r in reservas))
    return len(reservas)


async def unica_entrega(api):
    (entrega,) = (await api.get("/api/entregas")).json()
    return (await api.get(f"/api/entregas/{entrega['id']}")).json()


async def test_entrega_assinada(api, entregador, destino):
    cadastro, evento = await preparar(api, destino.url)
    assert await rodada(entregador) == 1

    ((cabecalhos, corpo),) = destino.recebidas
    # verify() confere assinatura e horário, como faria quem recebe.
    mensagem = Webhook(cadastro["segredo"]).verify(corpo, cabecalhos)
    assert mensagem["type"] == "pedido.pago"
    assert mensagem["data"] == {"pedido": 7}
    assert cabecalhos["webhook-id"] == evento["id"]

    entrega = await unica_entrega(api)
    assert entrega["situacao"] == "entregue"
    assert entrega["historico"][0]["status_http"] == 200
    assert entrega["historico"][0]["resposta"] == "corpo"


async def test_tenta_de_novo_ate_dar_certo(api, entregador, destino):
    destino.respostas = ["500 Erro", "302 Found"]
    await preparar(api, destino.url)
    for _ in range(4):
        await rodada(entregador)

    entrega = await unica_entrega(api)
    assert entrega["situacao"] == "entregue"
    assert [t["status_http"] for t in entrega["historico"]] == [500, 302, 200]
    # O id não muda entre tentativas: é por ele que o destino evita processar duas vezes.
    assert len({c["webhook-id"] for c, _ in destino.recebidas}) == 1


async def test_desiste_no_limite_e_aceita_reenvio(api, entregador, destino):
    destino.respostas = ["500 Erro"] * 3
    await preparar(api, destino.url)
    for _ in range(5):
        await rodada(entregador)

    entrega = await unica_entrega(api)
    assert (entrega["situacao"], entrega["tentativas"]) == ("falhou", 3)
    assert entrega["ultimo_problema"] == "HTTP 500"

    assert (await api.post(f"/api/entregas/{entrega['id']}/reenviar")).status_code == 202
    await rodada(entregador)
    assert (await unica_entrega(api))["situacao"] == "entregue"
    assert (await api.post(f"/api/entregas/{entrega['id']}/reenviar")).status_code == 409


async def test_410_encerra_na_hora(api, entregador, destino):
    destino.respostas = ["410 Gone"]
    await preparar(api, destino.url)
    await rodada(entregador)
    entrega = await unica_entrega(api)
    assert (entrega["situacao"], entrega["tentativas"]) == ("falhou", 1)


async def test_registra_demora_e_conexao_recusada(api, entregador, destino):
    destino.atraso = 1
    await preparar(api, destino.url)
    await api.post("/api/destinos", json={"nome": "Fechado", "url": "http://127.0.0.1:1/"})
    await rodada(entregador)
    assert (await unica_entrega(api))["ultimo_problema"] == "Sem resposta em 0.5 s"

    await api.post("/api/eventos", json={"tipo": "teste", "dados": {}})
    await rodada(entregador)
    problemas = {
        e["destino"]: e["ultimo_problema"] for e in (await api.get("/api/entregas")).json()
    }
    assert problemas["Fechado"] == "Não foi possível conectar (ConnectError)"


async def test_duas_instancias_nunca_pegam_a_mesma_entrega(api, pool, config, destino):
    await api.post("/api/destinos", json={"nome": "Loja", "url": destino.url})
    for i in range(60):
        await api.post("/api/eventos", json={"tipo": "teste", "dados": {"i": i}})

    instancias = [Entregador(pool, config) for _ in range(6)]
    lotes = await asyncio.gather(*(i.reservar(10) for i in instancias))
    ids = [r.id for lote in lotes for r in lote]
    assert len(ids) == len(set(ids)) == 60


async def test_entrega_volta_a_fila_se_o_processo_morrer(api, pool, config, destino):
    await preparar(api, destino.url)
    config.reserva_s = 0.2
    entregador = Entregador(pool, config)

    (abandonada,) = await entregador.reservar(10)  # reservou e "morreu" antes de enviar
    assert await entregador.reservar(10) == []
    await asyncio.sleep(0.3)
    (retomada,) = await entregador.reservar(10)
    assert (retomada.id, retomada.numero) == (abandonada.id, 2)

    # O processo antigo volta atrasado com erro: não pode desfazer o sucesso do novo.
    await entregador.entregar(retomada)
    destino.respostas = ["500 Erro"]
    await entregador.entregar(abandonada)
    assert (await unica_entrega(api))["situacao"] == "entregue"


async def test_destino_pausado_segura_as_entregas(api, entregador, destino):
    cadastro, _ = await preparar(api, destino.url)
    await api.patch(f"/api/destinos/{cadastro['id']}", json={"ativo": False})
    assert await rodada(entregador) == 0
    await api.patch(f"/api/destinos/{cadastro['id']}", json={"ativo": True})
    assert await rodada(entregador) == 1


async def test_ciclo_completo_em_segundo_plano(api, pool, config, destino):
    destino.respostas = ["500 Erro"]
    tarefa = asyncio.create_task(Entregador(pool, config).rodar())
    await preparar(api, destino.url)
    async with asyncio.timeout(10):
        while (await unica_entrega(api))["situacao"] != "entregue":  # noqa: ASYNC110
            await asyncio.sleep(0.05)
    tarefa.cancel()
