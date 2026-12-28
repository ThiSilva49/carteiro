import random


def calcular_espera(
    tentativa: int, base: float, maxima: float, retry_after: str | None = None
) -> float:
    """Segundos até a próxima tentativa: 10 s, 30 s, 90 s, 4 min 30 s...

    A variação de 20% evita que mil entregas que falharam juntas voltem todas no
    mesmo segundo e derrubem de novo um destino que acabou de se recuperar.
    """
    espera = min(base * 3 ** (tentativa - 1), maxima)
    espera *= random.uniform(0.8, 1.2)  # noqa: S311 (não é uso criptográfico)

    if retry_after and retry_after.isascii() and retry_after.isdigit():
        espera = max(espera, min(int(retry_after[:9]), maxima))
    return espera
