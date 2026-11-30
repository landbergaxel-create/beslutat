from datetime import datetime

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from beslutsdata.models import Nyhet
from beslutsdata.nyheter import FLODEN, hamta_alla, tolka_flode

from .conftest import FIXTURES


def _las(namn):
    return (FIXTURES / namn).read_bytes()


def test_tolka_regeringen():
    poster = tolka_flode(_las("regeringen_pressmeddelanden.xml"))
    assert len(poster) == 4
    p = poster[0]
    assert p.titel == "Regeringen ska analysera behovet av statligt engagemang i Stegra"
    assert p.url.startswith("https://www.regeringen.se/pressmeddelanden/")
    # 16:14:45 +01:00 lagras som naiv UTC
    assert p.publicerad == datetime(2026, 11, 30, 15, 14, 45)


def test_tolka_riksdagen_tar_bort_slutdatum():
    p = tolka_flode(_las("riksdagen_aktuellt.xml"))[0]
    assert p.titel == "Ulf Kristersson (M) godkändes som statsminister"
    assert p.sammanfattning.endswith("till statsminister.")


def test_tolka_atom():
    atom = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>urn:1</id><title>Partiet säger</title><link href="https://example.org/1"/>
      <updated>2026-11-30T10:00:00Z</updated><summary>&lt;p&gt;Text&lt;/p&gt;</summary></entry></feed>"""
    [p] = tolka_flode(atom)
    assert (p.extern_id, p.titel, p.url, p.sammanfattning) == ("urn:1", "Partiet säger", "https://example.org/1", "Text")


def _mock():
    filer = {"regeringen": "regeringen_pressmeddelanden.xml", "riksdagen": "riksdagen_aktuellt.xml"}

    def svar(request):
        for nyckel, fil in filer.items():
            if nyckel in request.url.host:
                return httpx.Response(200, content=_las(fil))
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(svar))


def test_hamta_alla_ar_idempotent(db):
    assert hamta_alla(db, _mock()) == {f.kod: 4 for f in FLODEN}
    assert hamta_alla(db, _mock()) == {f.kod: 0 for f in FLODEN}
    assert db.scalar(select(func.count(Nyhet.id))) == 8


def test_nyhetssidor(db):
    hamta_alla(db, _mock())
    with TestClient(__import__("beslutsdata.web.app", fromlist=["app"]).app) as c:
        alla = c.get("/nyheter").text
        assert "Stegra" in alla and "statsminister" in alla
        bara_rd = c.get("/nyheter?kategori=riksdagen").text
        assert "statsminister" in bara_rd and "Stegra" not in bara_rd
        assert "Inga partiflöden" in c.get("/nyheter?kategori=parti").text
        assert len(c.get("/api/nyheter?kategori=regeringen").json()) == 4
        assert "Stegra" in c.get("/").text
