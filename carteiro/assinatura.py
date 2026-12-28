"""Assinatura no formato Standard Webhooks (https://www.standardwebhooks.com).

Quem recebe usa a mesma conta para ter certeza de que a mensagem veio daqui, não
foi alterada e não é uma cópia antiga reenviada por alguém.
"""

import base64
import hashlib
import hmac
import secrets

PREFIXO = "whsec_"


def gerar_segredo() -> str:
    return PREFIXO + base64.b64encode(secrets.token_bytes(32)).decode()


def assinar(segredo: str, id_mensagem: str, momento: int, corpo: str) -> str:
    chave = base64.b64decode(segredo.removeprefix(PREFIXO))
    conteudo = f"{id_mensagem}.{momento}.{corpo}".encode()
    resumo = hmac.new(chave, conteudo, hashlib.sha256).digest()
    return "v1," + base64.b64encode(resumo).decode()


def cabecalhos(segredos: list[str], id_mensagem: str, momento: int, corpo: str) -> dict[str, str]:
    """Com mais de um segredo, vai uma assinatura de cada: basta uma conferir."""
    return {
        "webhook-id": id_mensagem,
        "webhook-timestamp": str(momento),
        "webhook-signature": " ".join(
            assinar(segredo, id_mensagem, momento, corpo) for segredo in segredos
        ),
    }
