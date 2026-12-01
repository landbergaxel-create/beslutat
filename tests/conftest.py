import json
import os
import tempfile
from pathlib import Path

# Måste sättas innan beslutsdata importeras.
_tmp = tempfile.mkdtemp()
# TEST_DATABASE_URL=postgresql://... kör testerna mot PostgreSQL i stället.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db")
os.environ["SECRET_KEY"] = "test-nyckel"

import httpx  # noqa: E402
import pytest  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def _las(namn: str) -> dict:
    return json.loads((FIXTURES / namn).read_text())


def mock_riksdagen() -> httpx.Client:
    """En httpx-klient som svarar med sparade API-svar i stället för att gå ut på nätet."""

    def hantera(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/dokumentlista/" and request.url.params.get("doktyp") == "prop":
            if request.url.params.get("bet") == "292":
                return httpx.Response(200, json=_las("dokumentlista_prop292.json"))
            return httpx.Response(200, json={"dokumentlista": {"@traffar": "0"}})
        if path == "/dokumentlista/" and request.url.params.get("bet") == "JuU3":
            return httpx.Response(200, json=_las("dokumentlista_JuU3.json"))
        if path == "/dokumentlista/":
            return httpx.Response(200, json=_las("dokumentlista.json"))
        if path == "/dokumentstatus/HE01JuU3.json":
            return httpx.Response(200, json=_las("dokumentstatus_JuU3.json"))
        if path == "/dokumentstatus/HD01UbU30.json":
            return httpx.Response(200, json=_las("dokumentstatus_UbU30.json"))
        if path == "/dokument/HD03292.html":
            return httpx.Response(200, text=(FIXTURES / "prop_HD03292.html").read_text(encoding="utf-8"))
        if path == "/anforandelista/" and request.url.params.get("beteckning") == "UbU30":
            return httpx.Response(200, json=_las("anforandelista_UbU30.json"))
        if path.startswith("/anforande/HD09157-") and (FIXTURES / f"anforande_{path.rsplit('/', 1)[1]}").exists():
            return httpx.Response(200, json=_las(f"anforande_{path.rsplit('/', 1)[1]}"))
        if path == "/voteringlista/" and request.url.params.get("bet") == "UbU30":
            return httpx.Response(200, json=_las("voteringlista_UbU30.json"))
        return httpx.Response(404)

    return httpx.Client(base_url="https://data.riksdagen.se", transport=httpx.MockTransport(hantera))


@pytest.fixture
def db():
    from beslutsdata.db import SessionLocal, engine
    from beslutsdata.models import Base

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        yield s


@pytest.fixture
def importerad(db):
    """Databas med betänkandet UbU30 importerat."""
    from beslutsdata.importer import kor_import
    from beslutsdata.kallor.riksdagen import Riksdagen

    kor_import(db, Riksdagen(client=mock_riksdagen(), paus=0), max_antal=1)
    return db
