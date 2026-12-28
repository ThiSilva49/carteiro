from importlib.resources import files

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


def criar_pool(url: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        url,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"row_factory": dict_row},
        check=AsyncConnectionPool.check_connection,
    )


async def criar_tabelas(pool: AsyncConnectionPool) -> None:
    async with pool.connection() as con:
        # A trava evita que duas instâncias subindo juntas criem as tabelas ao mesmo tempo.
        await con.execute("select pg_advisory_xact_lock(hashtext('carteiro:esquema'))")
        await con.execute(files("carteiro").joinpath("esquema.sql").read_bytes())
