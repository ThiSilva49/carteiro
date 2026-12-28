"""Tira entregas da fila, envia e decide o que fazer com a resposta.

A fila é a própria tabela `entregas`. Várias instâncias podem rodar ao mesmo tempo:
o `for update skip locked` faz cada uma pegar linhas diferentes, sem esperar pelas outras.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from uuid import UUID

import httpx
from psycopg_pool import AsyncConnectionPool

from .assinatura import cabecalhos
from .config import Config
from .espera import calcular_espera
from .rede import DestinoBloqueado, TransporteSeguro

log = logging.getLogger("carteiro")

LIMITE_RESPOSTA = 500

# Reservar é empurrar `proxima_em` para a frente. Se este processo morrer no meio do
# envio, ninguém precisa limpar nada: passado o prazo, a entrega volta sozinha à fila.
RESERVAR = """
with escolhidas as (
  select e.id
  from entregas e
  join destinos d on d.id = e.destino_id
  where e.situacao = 'pendente' and e.proxima_em <= now() and d.ativo
  order by e.proxima_em
  limit %(limite)s
  for update of e skip locked
)
update entregas e
set tentativas = e.tentativas + 1,
    proxima_em = now() + make_interval(secs => %(reserva)s)
from escolhidas, destinos d, eventos v
where e.id = escolhidas.id and d.id = e.destino_id and v.id = e.evento_id
returning e.id, e.tentativas as numero, e.evento_id, d.url, v.corpo,
  case when d.segredo_anterior_ate > now() then array[d.segredo, d.segredo_anterior]
       else array[d.segredo] end as segredos
"""

# O filtro por `tentativas` descarta o resultado de um envio que demorou tanto que a
# reserva venceu e outra instância já assumiu a entrega.
CONCLUIR = """
update entregas
set situacao = %(situacao)s,
    proxima_em = now() + make_interval(secs => %(espera)s),
    concluida_em = case when %(situacao)s = 'pendente' then null else now() end
where id = %(id)s and tentativas = %(numero)s and situacao = 'pendente'
"""

REGISTRAR = """
insert into tentativas (entrega_id, numero, status_http, erro, resposta, duracao_ms)
values (%(id)s, %(numero)s, %(status)s, %(erro)s, %(resposta)s, %(duracao)s)
"""


@dataclass(frozen=True)
class Reserva:
    id: UUID
    numero: int
    evento_id: UUID
    url: str
    segredos: list[str]
    corpo: str


@dataclass(frozen=True)
class Resultado:
    status: int | None = None
    erro: str | None = None
    resposta: str | None = None
    retry_after: str | None = None

    @property
    def sucesso(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    @property
    def desistir(self) -> bool:
        """410 Gone: o destino avisou que aquele endereço não existe mais."""
        return self.status == 410


class Entregador:
    def __init__(self, pool: AsyncConnectionPool, config: Config):
        self._pool = pool
        self._config = config
        transporte = None if config.permitir_rede_interna else TransporteSeguro()
        self._cliente = httpx.AsyncClient(
            transport=transporte,
            timeout=config.tempo_limite_s,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": "Carteiro/1.0", "Accept-Encoding": "identity"},
        )

    async def rodar(self) -> None:
        """Mantém até `simultaneas` envios em andamento, até ser cancelado."""
        andamento: set[asyncio.Task] = set()
        try:
            while True:
                reservas = await self._reservar_com_folga(self._config.simultaneas - len(andamento))
                andamento |= {asyncio.create_task(self.entregar(r)) for r in reservas}
                if andamento:
                    # Assim que um envio termina, a vaga dele já pode ser usada.
                    prontas, andamento = await asyncio.wait(
                        andamento, timeout=1, return_when=asyncio.FIRST_COMPLETED
                    )
                    for tarefa in prontas:
                        if erro := tarefa.exception():
                            log.error("Falha ao registrar uma entrega", exc_info=erro)
                else:
                    await asyncio.sleep(1)
        finally:
            # Ao desligar, espera os envios em andamento para não repeti-los à toa.
            await asyncio.gather(*andamento, return_exceptions=True)
            await self._cliente.aclose()

    async def _reservar_com_folga(self, limite: int) -> list[Reserva]:
        if limite <= 0:
            return []
        try:
            return await self.reservar(limite)
        except Exception:
            log.exception("Falha ao ler a fila; tentando de novo em instantes")
            return []

    async def reservar(self, limite: int) -> list[Reserva]:
        async with self._pool.connection() as con:
            cursor = await con.execute(
                RESERVAR, {"limite": limite, "reserva": self._config.reserva_s}
            )
            return [Reserva(**linha) for linha in await cursor.fetchall()]

    async def entregar(self, reserva: Reserva) -> None:
        inicio = time.monotonic()
        resultado = await self._enviar(reserva)
        duracao = round((time.monotonic() - inicio) * 1000)

        if resultado.sucesso:
            situacao = "entregue"
        elif resultado.desistir or reserva.numero >= self._config.max_tentativas:
            situacao = "falhou"
        else:
            situacao = "pendente"

        espera = 0.0
        if situacao == "pendente":
            espera = calcular_espera(
                reserva.numero,
                self._config.espera_base_s,
                self._config.espera_maxima_s,
                resultado.retry_after,
            )

        async with self._pool.connection() as con:
            await con.execute(
                REGISTRAR,
                {
                    "id": reserva.id,
                    "numero": reserva.numero,
                    "status": resultado.status,
                    "erro": resultado.erro,
                    "resposta": resultado.resposta,
                    "duracao": duracao,
                },
            )
            await con.execute(
                CONCLUIR,
                {
                    "id": reserva.id,
                    "numero": reserva.numero,
                    "situacao": situacao,
                    "espera": espera,
                },
            )

    async def _enviar(self, reserva: Reserva) -> Resultado:
        assinados = cabecalhos(
            reserva.segredos, str(reserva.evento_id), int(time.time()), reserva.corpo
        )
        try:
            # O limite do httpx vale por operação; este vale para o envio inteiro.
            async with asyncio.timeout(self._config.tempo_limite_s):
                async with self._cliente.stream(
                    "POST",
                    reserva.url,
                    content=reserva.corpo.encode(),
                    headers={"Content-Type": "application/json", **assinados},
                ) as resposta:
                    return Resultado(
                        status=resposta.status_code,
                        resposta=await _ler_inicio(resposta),
                        retry_after=resposta.headers.get("retry-after"),
                    )
        except (TimeoutError, httpx.TimeoutException):
            return Resultado(erro=f"Sem resposta em {self._config.tempo_limite_s:g} s")
        except DestinoBloqueado as erro:
            return Resultado(erro=str(erro))
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as erro:
            return Resultado(erro=f"Não foi possível conectar ({type(erro).__name__})")


async def _ler_inicio(resposta: httpx.Response) -> str:
    """Guarda só o começo da resposta, sem baixar o resto."""
    lido = b""
    async for pedaco in resposta.aiter_raw():
        lido += pedaco
        if len(lido) >= LIMITE_RESPOSTA:
            break
    # O PostgreSQL não aceita o caractere nulo em texto.
    return lido[:LIMITE_RESPOSTA].decode(errors="replace").replace("\x00", "")
