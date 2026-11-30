from datetime import date

from sqlalchemy import func, select

from beslutsdata.importer import kor_import
from beslutsdata.kallor.riksdagen import Riksdagen
from beslutsdata.models import Beslut, Person, Rost, Votering
from beslutsdata.text import html_till_text

from .conftest import mock_riksdagen


def test_html_till_text():
    assert html_till_text("<p>Hej &ouml;</p><p>Rad<br/>två</p>") == "Hej ö\n\nRad\ntvå"
    assert html_till_text("&amp;lt;b&amp;gt;") == "<b>"
    assert html_till_text(None) == ""


def test_hamta_betankande():
    kalla = Riksdagen(client=mock_riksdagen(), paus=0)
    [b] = list(kalla.hamta(rm="2025/26", max_antal=1))

    assert b.extern_id == "HD01UbU30"
    assert b.beteckning == "2025/26:UbU30"
    assert b.titel == "Skärpta villkor för friskolesektorn"
    assert b.ansvarig == "Utbildningsutskottet"
    assert b.beslutsdatum == date(2026, 8, 13)
    assert "värdeöverföringsförbud" in b.sammanfattning
    assert len(b.punkter) == 7

    p1 = b.punkter[0]
    assert p1.beslutstyp == "acklamation" and p1.voteringar == []

    p2 = b.punkter[1]
    assert p2.rubrik == "Förbud mot vinstutdelning"
    [v] = p2.voteringar
    assert v.avser == "sakfrågan"
    assert len(v.roster) == 349


def test_import_ar_idempotent(db):
    kalla = Riksdagen(client=mock_riksdagen(), paus=0)
    kor_import(db, kalla, max_antal=1)
    kor_import(db, kalla, max_antal=1)

    assert db.scalar(select(func.count(Beslut.id))) == 1
    assert db.scalar(select(func.count(Votering.id))) == 4
    assert db.scalar(select(func.count(Rost.id))) == 4 * 349
    assert db.scalar(select(func.count(Person.id))) == 349


def test_rostsiffror_stammer_med_riksdagen(importerad):
    # Riksdagens egen sammanställning för UbU30 punkt 2: Ja 199, Nej 148, Frånvarande 2.
    beslut = importerad.scalar(select(Beslut))
    v = beslut.punkter[1].voteringar[0]
    assert (v.ja, v.nej, v.avstar, v.franvarande) == (199, 148, 0, 2)
