from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    """Lida das variáveis de ambiente com prefixo CARTEIRO_ ou de um arquivo .env."""

    model_config = SettingsConfigDict(env_prefix="CARTEIRO_", env_file=".env", extra="ignore")

    banco: str
    chave_api: str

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
