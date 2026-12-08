from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker


def postgres_url(secret: SecretStr) -> URL:
    try:
        url = make_url(secret.get_secret_value())
    except ArgumentError:
        raise ValueError("Invalid AgentCore PostgreSQL URL.") from None
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError("AgentCore requires PostgreSQL.")
    return url.set(drivername="postgresql+psycopg")


class Database:
    def __init__(self, url: SecretStr) -> None:
        self.engine = create_engine(
            postgres_url(url),
            pool_pre_ping=True,
            pool_timeout=3,
            connect_args={"connect_timeout": 3},
            hide_parameters=True,
        )
        self.session = sessionmaker(self.engine, expire_on_commit=False)

    def is_ready(self) -> bool:
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL statement_timeout = '2s'"))
                conn.execute(text("SELECT 1 FROM settings LIMIT 1"))
        except SQLAlchemyError:
            return False
        return True
