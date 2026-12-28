from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    """Lida das variáveis de ambiente com prefixo CARTEIRO_ ou de um arquivo .env."""

    model_config = SettingsConfigDict(env_prefix="CARTEIRO_", env_file=".env", extra="ignore")

    banco: str
    # Vazia, ela deixaria entrar quem não mandasse chave nenhuma.
    chave_api: str = Field(min_length=1)

    porta: int = 8000
    # Libera destinos em localhost e redes internas. Use só em desenvolvimento.
    permitir_rede_interna: bool = False
    # Destinos de mentira e botão de demonstração no painel.
    demo: bool = False

    max_tentativas: int = 8
    espera_base_s: float = 10
    espera_maxima_s: float = 6 * 60 * 60
    tempo_limite_s: float = 10
    # Por quanto tempo uma entrega fica reservada. Precisa ser maior que o tempo limite.
    reserva_s: float = 60
    simultaneas: int = 20
    # Eventos concluídos há mais tempo que isto são apagados. Zero guarda para sempre.
    guardar_dias: int = Field(default=30, ge=0)

    @model_validator(mode="after")
    def _conferir_reserva(self) -> Self:
        if self.reserva_s <= self.tempo_limite_s:
            raise ValueError("reserva_s precisa ser maior que tempo_limite_s")
        return self
