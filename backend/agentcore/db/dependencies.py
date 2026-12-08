from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from agentcore.api.errors import ApiError
from agentcore.db.connection import Database


def db_session(request: Request) -> Iterator[Session]:
    database: Database | None = request.app.state.database
    if database is None:
        raise ApiError(503, "not_ready", "Service is not ready.")
    with database.session() as session:
        yield session


DbSession = Annotated[Session, Depends(db_session)]
