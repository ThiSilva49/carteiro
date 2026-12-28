"""Impede que um destino cadastrado aponte para dentro da nossa própria rede (SSRF).

Sem isto, alguém poderia cadastrar http://169.254.169.254 e ler, pela resposta
gravada, as credenciais da máquina na nuvem.
"""

import asyncio
import ipaddress
import socket

import httpx


class DestinoBloqueado(Exception):
    pass


def ip_publico(ip: str) -> bool:
    endereco = ipaddress.ip_address(ip)
    if isinstance(endereco, ipaddress.IPv6Address):
        # IPv4 embutido em IPv6 (::ffff:127.0.0.1, NAT64, 6to4) contornaria a regra.
        if endereco.ipv4_mapped:
            endereco = endereco.ipv4_mapped
        elif endereco.sixtofour or endereco in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return endereco.is_global and not endereco.is_multicast


async def resolver(host: str, porta: int) -> list[str]:
    loop = asyncio.get_running_loop()
    respostas = await loop.getaddrinfo(host, porta, type=socket.SOCK_STREAM)
    return [endereco[0] for *_, endereco in respostas]


class TransporteSeguro(httpx.AsyncBaseTransport):
    """Resolve o nome uma vez, confere o IP e conecta exatamente naquele IP.

    Conferir o nome e deixar o cliente resolver de novo abriria uma brecha: o DNS
    poderia responder um IP público na conferência e um interno na conexão.
    """

    def __init__(self, interno: httpx.AsyncBaseTransport | None = None):
        self._interno = interno or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        porta = request.url.port or (443 if request.url.scheme == "https" else 80)
        ips = await resolver(host, porta)
        if not ips or not all(ip_publico(ip) for ip in ips):
            raise DestinoBloqueado(f"{host} aponta para um endereço que não é público")

        # O cabeçalho Host já foi definido com o nome original; o sni_hostname faz o
        # certificado ser conferido contra o nome, e não contra o IP.
        request.url = request.url.copy_with(host=ips[0])
        request.extensions = {**request.extensions, "sni_hostname": host}
        return await self._interno.handle_async_request(request)

    async def aclose(self) -> None:
        await self._interno.aclose()
