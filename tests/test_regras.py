from datetime import UTC, datetime

import httpx
import pytest
from standardwebhooks import Webhook

from carteiro import rede
from carteiro.assinatura import assinar, gerar_segredo
from carteiro.config import Config
from carteiro.espera import calcular_espera
from carteiro.rede import DestinoBloqueado, TransporteSeguro, ip_publico


def test_configuracao_perigosa_nao_sobe():
    with pytest.raises(ValueError, match="chave_api"):
        Config(_env_file=None, banco="x", chave_api="")
    with pytest.raises(ValueError, match="reserva_s"):
        Config(_env_file=None, banco="x", chave_api="x", reserva_s=5, tempo_limite_s=10)


def test_assinatura_bate_com_a_biblioteca_oficial():
    segredo, corpo = gerar_segredo(), '{"nome":"São João"}'
    momento = datetime.now(UTC)
    esperado = Webhook(segredo).sign("msg_1", momento, corpo)
    assert assinar(segredo, "msg_1", int(momento.timestamp()), corpo) == esperado


@pytest.mark.parametrize(("tentativa", "centro"), [(1, 10), (2, 30), (3, 90), (20, 3600)])
def test_espera_cresce_ate_o_maximo(tentativa, centro):
    for _ in range(50):
        assert centro * 0.8 <= calcular_espera(tentativa, 10, 3600) <= centro * 1.2


def test_espera_respeita_retry_after():
    assert calcular_espera(1, 10, 3600, "120") == 120
    assert calcular_espera(1, 10, 3600, "999999") == 3600
    assert calcular_espera(1, 10, 3600, "Wed, 21 Oct 2026 07:28:00 GMT") <= 12


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.0.1",
        "169.254.169.254",
        "0.0.0.0",  # noqa: S104
        "::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
    ],
)
def test_ip_interno_nao_passa(ip):
    assert not ip_publico(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700:4700::1111"])
def test_ip_publico_passa(ip):
    assert ip_publico(ip)


async def test_conecta_no_ip_conferido_mantendo_o_nome(monkeypatch):
    async def resolver(host, porta):
        return ["8.8.8.8"]

    recebido = {}

    def responder(request: httpx.Request) -> httpx.Response:
        recebido.update(
            ip=request.url.host,
            host=request.headers["host"],
            sni=request.extensions["sni_hostname"],
        )
        return httpx.Response(200)

    monkeypatch.setattr(rede, "resolver", resolver)
    transporte = TransporteSeguro(httpx.MockTransport(responder))
    async with httpx.AsyncClient(transport=transporte) as cliente:
        await cliente.post("https://exemplo.com/webhook")
    assert recebido == {"ip": "8.8.8.8", "host": "exemplo.com", "sni": "exemplo.com"}


async def test_bloqueia_se_qualquer_ip_do_nome_for_interno(monkeypatch):
    async def resolver(host, porta):
        return ["8.8.8.8", "10.0.0.1"]

    monkeypatch.setattr(rede, "resolver", resolver)
    async with httpx.AsyncClient(transport=TransporteSeguro()) as cliente:
        with pytest.raises(DestinoBloqueado):
            await cliente.post("https://exemplo.com/webhook")
