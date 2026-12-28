import asyncio
import sys

import uvicorn

from .app import criar_app
from .config import Config


def main() -> None:
    config = Config()
    servidor = uvicorn.Server(
        uvicorn.Config(criar_app(config), host="0.0.0.0", port=config.porta)  # noqa: S104
    )
    # O psycopg assíncrono não funciona no loop padrão do Windows.
    fabrica = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=fabrica) as executor:
        executor.run(servidor.serve())


if __name__ == "__main__":
    main()
