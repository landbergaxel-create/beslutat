import os



def _databas_url() -> str:
    """SQLite som standard. Värdtjänster som Render anger PostgreSQL som
    postgres://... eller postgresql://..., vilket görs om till psycopg-drivrutinen."""
    url = os.environ.get("DATABASE_URL", "sqlite:///beslut.db")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _databas_url()

# Sätt HTTPS_ONLY=1 i produktion så skickas inloggningscookien bara över HTTPS.
HTTPS_ONLY = os.environ.get("HTTPS_ONLY", "") == "1"


def _hemlig_nyckel() -> str:
    """Nyckel för att signera sessionscookies. Sätt SECRET_KEY i produktion."""
    if nyckel := os.environ.get("SECRET_KEY"):
        return nyckel
    import secrets
    from pathlib import Path

    fil = Path(".secret_key")
    if not fil.exists():
        fil.write_text(secrets.token_urlsafe(48))
    return fil.read_text().strip()


SECRET_KEY = _hemlig_nyckel()
