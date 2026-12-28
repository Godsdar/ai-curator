from alembic import command
from testcontainers.community.postgres import PostgresContainer

from app.core.db import Base
from tests.conftest import alembic_config


def test_migrations_go_up_down_up_and_match_models(postgres: PostgresContainer) -> None:
    """A separate database: the other tests need the shared one."""
    host = f"{postgres.get_container_host_ip()}:{postgres.get_exposed_port(5432)}"
    credentials = f"{postgres.username}:{postgres.password}"
    code, _ = postgres.exec(["createdb", "-U", postgres.username, "migrations"])
    assert code == 0
    url = f"postgresql+asyncpg://{credentials}@{host}/migrations"
    config = alembic_config(url)

    def tables() -> set[str]:
        code, output = postgres.exec(
            [
                "psql",
                "-U",
                postgres.username,
                "-d",
                "migrations",
                "-Atc",
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'",
            ]
        )
        assert code == 0
        return set(output.decode().split())

    command.upgrade(config, "head")
    assert tables() == {"alembic_version", *Base.metadata.tables}
    command.downgrade(config, "base")
    assert tables() == {"alembic_version"}
    command.upgrade(config, "head")
    # Fails when tables, columns or indexes changed without a migration. Alembic does not
    # compare CHECK constraints: test_database_rejects_bad_values covers those.
    command.check(config)
