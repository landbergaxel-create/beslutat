from sqlalchemy import create_engine, event, inspect, text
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

# Kolumner som tillkommit efter första versionen: (tabell, kolumn, SQL-typ).
# create_all() skapar nya tabeller men lägger inte till kolumner i befintliga,
# så de läggs till här. Byt till Alembic när schemat börjar ändras oftare.
_NYA_KOLUMNER = [
    ("beslut", "planerat_beslut", "DATE"),
    ("beslutspunkt", "reservationer", "VARCHAR(200)"),
    ("person", "fodd_ar", "INTEGER"),
    ("person", "kon", "VARCHAR(20)"),
    ("person", "bild_url", "TEXT"),
    ("person", "status", "VARCHAR(100)"),
    ("dokument", "departement", "VARCHAR(100)"),
    ("dokument", "statsrad", "VARCHAR(100)"),
    ("beslut", "utfall", "TEXT"),
    ("beslut", "kammarbeslut", "TEXT"),
    ("regelfakta", "lagradet", "JSON"),
    ("regelfakta", "lagradet_status", "VARCHAR(30)"),
    ("regelfakta", "eu", "JSON"),
    ("regelfakta", "eu_genomfor", "BOOLEAN"),
]


def init_db(eng=None) -> None:
    eng = eng or engine
    Base.metadata.create_all(eng)
    insp = inspect(eng)
    with eng.begin() as conn:
        for tabell, kolumn, typ in _NYA_KOLUMNER:
            if kolumn not in {c["name"] for c in insp.get_columns(tabell)}:
                conn.execute(text(f"ALTER TABLE {tabell} ADD COLUMN {kolumn} {typ}"))
                if kolumn == "planerat_beslut":
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_beslut_planerat_beslut ON beslut (planerat_beslut)"))
        if eng.dialect.name == "postgresql":
            # Fulltextsökning med svensk ordlista (se web/sok.py).
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_textavsnitt_fts ON textavsnitt USING GIN "
                "(to_tsvector('swedish', coalesce(rubrik, '') || ' ' || coalesce(text, '')))"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_beslut_fts ON beslut USING GIN "
                "(to_tsvector('swedish', coalesce(titel, '') || ' ' || coalesce(sammanfattning, '')))"
            ))
