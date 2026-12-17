from collections.abc import Generator
from typing import Annotated
from sqlmodel import Session, create_engine, select
from fastapi import Depends

from .config import config
from ..models.auth import User, UserCreate
from .auth import create_user_with_password

engine = create_engine(str(config.DATABASE_URL))


def get_db() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_db)]


def init_db(session: Session) -> None:
    from sqlalchemy import inspect
    from sqlmodel import SQLModel

    # Schema changes are owned by Alembic (see prestart.py). create_all is only
    # a safety net for a database that has no migrations yet: on a managed
    # database it would create tables ahead of Alembic and make the matching
    # migration fail with DuplicateTable.
    if not inspect(engine).has_table("alembic_version"):
        SQLModel.metadata.create_all(engine)

    user = session.exec(
        select(User).where(User.username == config.FIRST_SUPERUSER)
    ).first()
    
    if not user:
        user_in = UserCreate(
            username=config.FIRST_SUPERUSER,
            password=config.FIRST_SUPERUSER_PASSWORD,
            email=config.FIRST_SUPERUSER_EMAIL,
            is_superuser=True,
        )
        user = create_user_with_password(session, user_in, user_in.password)
