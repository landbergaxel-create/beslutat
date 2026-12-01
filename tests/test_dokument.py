"""Fulltext: tolkning av dokument, import, läsläge, flikar och sök."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from beslutsdata.dokumenttext import tolka
from beslutsdata.models import Beslut, Dokument
from beslutsdata.sok import markera, rakna, sokord, utdrag
from beslutsdata.web.app import app

from .conftest import FIXTURES, _las


# --- Tolkning ----------------------------------------------------------------

def test_tolka_pdf_html():
    d = tolka((FIXTURES / "prop_HD03292.html").read_text(encoding="utf-8"), "2025/26:292")
    assert d.sammanfattning.startswith("Propositionen innehåller förslag till ändringar i skollagen.")
    assert [(a.nr, a.rubrik, a.sida) for a in d.avsnitt] == [
        ("1", "Förslag till riksdagsbeslut", 3),
        ("2", "Förbud mot värdeöverföringar i vissa situationer", 3),  # rubrik över två rader
        ("2.1", "Ett värdeöverföringsförbud ska införas", 4),
    ]
    kap2 = d.avsnitt[1].text
    # Sidbrytning, avstavning och sidhuvud ("Prop. 2025/26:292") rensade, men "skol- och" kvar.
    assert "huvudmän i skolväsendet. Reglerna gäller skol- och förskolor." in kap2
    assert "Prop." not in kap2
    t21 = d.avsnitt[2].text
    assert t21.startswith("### Regeringens förslag")  # mellanrubrik
    assert "nyetablering & ägarbyte" in t21 and "\n\n4" not in t21  # lösa sidnummer borta


def test_tolka_strukturerad_html():
    html = _las("dokumentstatus_UbU30.json")["dokumentstatus"]["dokument"]["html"]
    d = tolka(html)
    rubriker = [a.rubrik for a in d.avsnitt]
    assert "Utskottets förslag till riksdagsbeslut" in rubriker
    assert "Förbud mot vinstutdelning" in rubriker
    assert "Förbud mot vinstutdelning, punkt 2 (S, V, MP)" in rubriker  # reservation
    assert d.sammanfattning.startswith("Utskottet ställer sig bakom regeringens förslag")
    assert "värdeöverföringsförbud ska" in d.sammanfattning  # inga ord delade av <span>
    res = next(a for a in d.avsnitt if a.rubrik.startswith("Förbud mot vinstutdelning, punkt 2"))
    assert res.nr == "1" and res.niva == 2


# --- Sökhjälp ----------------------------------------------------------------

def test_markera_och_utdrag():
    assert str(markera("<b>Förbudet</b> & förbud", "förbud")) == "&lt;b&gt;<mark>Förbudet</mark>&lt;/b&gt; &amp; <mark>förbud</mark>"
    assert rakna("Förbud, förbudet och förbuden", "förbud") == 3
    assert sokord('"exakt fras" -bort ord') == ["exakt fras", "ord"]
    u = str(utdrag("a " * 200 + "här är träffen " + "b " * 200, "träffen", 60))
    assert "<mark>träffen</mark>" in u and u.startswith("… ") and u.endswith(" …")


# --- Import ------------------------------------------------------------------

def test_import_av_dokument(importerad):
    b = importerad.scalar(select(Beslut))
    typer = [d.typ for d in b.dokument]
    assert typer == ["prop", "bet", "debatt", "mot", "mot", "mot", "mot", "rskr"]
    prop, bet, debatt = b.dokument[0], b.dokument[1], b.dokument[2]
    assert prop.text_hamtad and prop.beteckning == "2025/26:292" and len(prop.avsnitt) == 3
    assert prop.pdf_url == "https://data.riksdagen.se/dokument/HD03292.pdf"
    assert bet.text_hamtad and bet.sammanfattning
    # Debatten: talmannen utesluten, ordning efter anförandenummer.
    assert [a.rubrik for a in debatt.avsnitt] == ["Joar Forssell (L)", "Anders Ygeman (S)"]
    assert debatt.avsnitt[1].text == "Fru talman! Socialdemokraterna vill förbjuda vinstuttag i skolan.\n\nJag yrkar bifall till reservation 1."
    mot = b.dokument[3]
    assert mot.undertitel == "av Isabell Mixter m.fl. (V)" and not mot.avsnitt


def test_text_hamtas_bara_en_gang(importerad):
    from beslutsdata.importer import kor_import
    from beslutsdata.kallor.riksdagen import Riksdagen
    from .conftest import mock_riksdagen

    anrop = []
    klient = mock_riksdagen()
    klient.event_hooks["request"].append(lambda r: anrop.append(r.url.path))
    kor_import(importerad, Riksdagen(client=klient, paus=0), max_antal=1)
    assert "/dokument/HD03292.html" not in anrop
    assert not any(p.startswith("/anforande/") for p in anrop)


# --- Webb --------------------------------------------------------------------

@pytest.fixture
def klient(importerad):
    with TestClient(app) as c:
        yield c


def _dok(db, typ):
    return db.scalar(select(Dokument).where(Dokument.typ == typ))


def test_flikar(klient, importerad):
    sida = klient.get("/beslut/1").text
    for f in ("Propositionen", "Betänkandet", "Debatten", "Motioner"):
        assert f in sida
    prop = klient.get("/beslut/1?flik=proposition").text
    assert "Vad regeringen föreslog" in prop and "Propositionens huvudsakliga innehåll" in prop
    assert "Förbud mot värdeöverföringar i vissa situationer" in prop  # kapitellistan
    assert "HD03292.pdf" in prop and "Alla dokument" in prop
    assert "Anders Ygeman (S)" in klient.get("/beslut/1?flik=debatt").text
    assert "Isabell Mixter m.fl. (V)" in klient.get("/beslut/1?flik=motioner").text
    assert "Beslutspunkter" in klient.get("/beslut/1?flik=finnsinte").text


def test_lasläge_och_sok_i_dokument(klient, importerad):
    prop = _dok(importerad, "prop")
    sida = klient.get(f"/dokument/{prop.id}").text
    assert "Ladda ner PDF" in sida and "Propositionens huvudsakliga innehåll" in sida
    traff = klient.get(f"/dokument/{prop.id}?q=värdeöverföringsförbud").text
    assert "<mark>värdeöverföringsförbud</mark>" in traff.lower() or "<mark>Värdeöverföringsförbud</mark>" in traff
    assert "2 träffar" in traff  # rubrik 2.1 + dess brödtext (sammanfattningen räknas inte)
    # Länk direkt till ett avsnitt.
    assert 'id="a2"' in klient.get(f"/dokument/{prop.id}?avsnitt=2").text
    assert klient.get("/dokument/999999").status_code == 404
    mot = _dok(importerad, "mot")
    assert klient.get(f"/dokument/{mot.id}").status_code == 404  # motioner har bara PDF


def test_sok(klient):
    sida = klient.get("/sok?q=vinstuttag").text
    assert "1 beslut med träffar" in sida
    assert "Debatt" in sida and "<mark>vinstuttag</mark>" in sida
    bara_prop = klient.get("/sok?q=vinstuttag&typ=prop").text
    assert "Anders Ygeman" not in bara_prop
    assert "Inga träffar" in klient.get("/sok?q=finnsinteallsnågonstans").text
    # Sökfältet i sidhuvudet går till /sok
    assert 'action="/sok"' in klient.get("/").text


def test_markering_foljer_ordstam():
    assert str(markera("Vinstuttag och vinstuttagen", "vinstuttagen")) == "<mark>Vinstuttag</mark> och <mark>vinstuttagen</mark>"
    assert rakna("friskola, friskolor, friskolornas", "friskolor") == 3
