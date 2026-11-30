from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from .config import DATABASE_URL
from .models import Base


def skapa_engine(url: str = DATABASE_URL):
    engine = create_engine(url, pool_pre_ping=True)
    if url.startswith("sqlite"):
        # SQLite kräver detta för att ON DELETE CASCADE ska fungera.
        @event.listens_for(engine, "connect")
        def _fk_pa(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


engine = skapa_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db(eng=None) -> None:
    Base.metadata.create_all(eng or engine)
