from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker


def get_session(request: Request) -> Iterator[Session]:
    """Yield one session per request; anything not committed by a service is rolled back.

    The session is closed only after the response has been validated, which needs a free thread.
    Commit or roll back before returning, reads included: otherwise finished requests keep their
    connections while waiting for threads that are themselves waiting for a connection.
    """
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    with session_factory() as session:
        yield session


type SessionDep = Annotated[Session, Depends(get_session)]
