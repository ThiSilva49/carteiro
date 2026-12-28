import ipaddress
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from .rede import ip_publico

Situacao = Literal["pendente", "entregue", "falhou"]


def _validar_tipo(tipo: str) -> str:
    if len(tipo) > 100 or not re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)*", tipo):
        raise ValueError(f"Tipo inválido: {tipo[:40]}. Use letras minúsculas, como pedido.pago")
    return tipo


Tipo = Annotated[str, AfterValidator(_validar_tipo)]


def _validar_url(url: str) -> str:
    partes = urlsplit(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ValueError("Use um endereço completo, começando com https:// ou http://")
    if partes.username or partes.password:
        raise ValueError("Não coloque usuário e senha no endereço")
    _ = partes.port  # levanta ValueError se a porta for inválida
    return url


def aponta_para_ip_interno(url: str) -> bool:
    """Aviso já no cadastro. A conferência que vale é a do envio, feita após o DNS."""
    try:
        ipaddress.ip_address(host := urlsplit(url).hostname or "")
    except ValueError:
        return host == "localhost"
    return not ip_publico(host)


class NovoDestino(BaseModel):
    nome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    url: Annotated[str, StringConstraints(max_length=2000), AfterValidator(_validar_url)]
    tipos: list[Tipo] = Field(default=[], max_length=50, description="Vazio recebe todos")


class MudancaDestino(BaseModel):
    ativo: bool


class Destino(BaseModel):
    id: UUID
    nome: str
    url: str
    tipos: list[str]
    ativo: bool
    criado_em: datetime
    falhas: int = Field(default=0, description="Entregas que falharam de vez")


class DestinoCriado(Destino):
    segredo: str = Field(description="Aparece só nesta resposta. Guarde em quem recebe.")


class ReenvioEmLote(BaseModel):
    entregas: int = Field(description="Quantas voltaram para a fila")


class NovoEvento(BaseModel):
    tipo: Tipo = Field(examples=["pedido.pago"])
    dados: dict[str, Any] = Field(examples=[{"pedido": 1042, "total": 8990}])


class EventoAceito(BaseModel):
    id: UUID
    entregas: int
    repetido: bool = Field(description="Verdadeiro se a chave de idempotência já tinha sido usada")


class Entrega(BaseModel):
    id: UUID
    evento_id: UUID
    tipo: str
    destino: str
    situacao: Situacao
    tentativas: int
    ultimo_problema: str | None
    proxima_em: datetime | None
    criado_em: datetime
    concluida_em: datetime | None


class Tentativa(BaseModel):
    numero: int
    status_http: int | None
    erro: str | None
    resposta: str | None
    duracao_ms: int
    feita_em: datetime


class EntregaDetalhada(Entrega):
    url: str
    dados: dict[str, Any]
    historico: list[Tentativa]


class Resumo(BaseModel):
    """Números das últimas 24 horas."""

    pendentes: int
    entregues: int
    falhas: int
    de_primeira: int
    demo: bool
