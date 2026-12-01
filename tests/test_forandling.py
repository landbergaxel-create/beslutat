"""Gratis förädling: Riksdagens metadata, röstanalys och regelbaserade fakta."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from beslutsdata import regelfakta as rf
from beslutsdata.models import Beslut, Beslutspunkt, Dokument, Regelfakta, Textavsnitt
from beslutsdata.statistik import berakna, tillkannagivanden
from beslutsdata.web.app import app


@pytest.fixture
def klient(importerad):
    with TestClient(app) as c:
        yield c


# --- 1. Riksdagens metadata -----------------------------------------------------

def test_departement_statsrad_och_utfall(importerad):
    b = importerad.scalar(select(Beslut))
    prop = next(d for d in b.dokument if d.typ == "prop")
    assert (prop.departement, prop.statsrad) == ("Utbildningsdepartementet", "Nina Larsson")
    assert prop.datum == date(2026, 6, 25)
    assert b.utfall.startswith("Bifall till propositionen")
    assert b.kammarbeslut == "Kammaren biföll utskottets förslag."


def test_regeringssidan_och_beslutssidan(klient):
    sida = klient.get("/regeringen").text
    assert "Utbildningsdepartementet" in sida and "Nina Larsson" in sida
    assert "Skärpta villkor för friskolesektorn" in sida
    beslut = klient.get("/beslut/1").text
    assert "Förslag från" in beslut and "Nina Larsson" in beslut
    assert "Bifall till propositionen" in beslut


# --- 2. Röstanalys ------------------------------------------------------------------

def test_majoriteter(importerad):
    d = berakna(importerad)
    assert sum(m["antal"] for m in d["majoriteter"]) == d["antal_voteringar"] == 4
    # Vinstutdelningen (199–148): SD, M, C, KD, L mot S, V, MP.
    assert any(m["partier"] == "SD, M, C, KD, L" for m in d["majoriteter"])
    assert isinstance(d["ovantade"], list)


def test_tillkannagivanden(importerad):
    b = importerad.scalar(select(Beslut))
    b.punkter.append(Beslutspunkt(
        ordning=99, nummer="8", rubrik="Utvärdering", utfall="utskottet", beslutstyp="röstning",
        forslag="Riksdagen ställer sig bakom det som utskottet anför om utvärdering och tillkännager detta för regeringen.\n"
                "Därmed bifaller riksdagen motionerna\n\n2025/26:4215 av Niels Paarup-Petersen m.fl. (C) och\n\n2025/26:4225 av Camilla Hansén m.fl. (MP)."))
    b.punkter.append(Beslutspunkt(ordning=100, nummer="9", rubrik="Föll", utfall="reservation 1",
                                  forslag="Riksdagen ... tillkännager detta för regeringen."))
    importerad.commit()
    t = tillkannagivanden(importerad)
    assert [x["rubrik"] for x in t] == ["Utvärdering"]  # punkten där utskottets förslag föll räknas inte
    assert t[0]["partier"] == ["C", "MP"]
    with TestClient(app) as c:
        assert "Tillkännagivanden till regeringen" in c.get("/statistik").text
        assert "Tillkännagivande till regeringen" in c.get(f"/beslut/{b.id}").text
        assert "Majoritet:" in c.get(f"/beslut/{b.id}").text


# --- 3. Regelbaserade fakta ----------------------------------------------------

def test_meningar_och_datum():
    assert rf.datum_i("börjar gälla den 1 juli 2027.") == date(2027, 7, 1)
    assert rf.datum_i("den dag som regeringen bestämmer") is None
    assert rf.meningar("### Rubrik\n\nEn mening. Två\nrader här.") == ["En mening.", "Två rader här."]


def test_ikraft_och_forsta_datum(importerad):
    b = importerad.scalar(select(Beslut))
    rader = rf.ikraft(b)
    assert rader[0]["kalla"] == "beslut" and rader[0]["datum"] == "2027-07-01"
    assert rf.forsta_ikraft(rader) == date(2027, 7, 1)
    # Riksdagens sammanfattning går före propositionen.
    assert rf.forsta_ikraft([{"kalla": "prop", "datum": "2026-01-01", "mening": ""},
                             {"kalla": "beslut", "datum": "2027-07-01", "mening": ""}]) == date(2027, 7, 1)


def test_belopp_och_remiss(importerad):
    b = importerad.scalar(select(Beslut))
    prop = next(d for d in b.dokument if d.typ == "prop")
    n = len(prop.avsnitt)
    prop.avsnitt += [
        Textavsnitt(ordning=n, nr="11", rubrik="Förslagens konsekvenser", niva=1, text="Inledning utan belopp."),
        Textavsnitt(ordning=n + 1, nr="11.1", rubrik="Ekonomiska följder för staten", niva=2,
                    text="Kostnaderna för Skolinspektionen beräknas till cirka 20 miljoner kronor per år. Inget belopp här."),
        Textavsnitt(ordning=n + 2, nr="6.3", rubrik="Värdeöverföringar", niva=2,
                    text="### Regeringens förslag\n\nX.\n\n### Remissinstanserna\n\nSkolverket tillstyrker förslaget.\n\n### Skälen\n\nY."),
    ]
    importerad.commit()
    belopp = rf.belopp(b)
    assert belopp == [{"mening": "Kostnaderna för Skolinspektionen beräknas till cirka 20 miljoner kronor per år.",
                       "avsnitt": "11.1", "rubrik": "Ekonomiska följder för staten"}]
    remiss, antal = rf.remiss(b)
    assert antal == 1 and remiss[0]["text"] == "Skolverket tillstyrker förslaget." and remiss[0]["avsnitt"] == "6.3"

    rf.berakna(importerad, b)
    importerad.commit()
    with TestClient(app) as c:
        sida = c.get(f"/beslut/{b.id}").text
        assert "Fakta ur dokumenten" in sida and "Ordagranna utdrag" in sida
        assert "cirka <strong>20 miljoner kronor</strong>" in sida
        assert "1 juli 2027" in sida
        assert "Skolverket tillstyrker förslaget." in sida


def test_fakta_beraknas_vid_import_och_borjar_galla(importerad):
    assert importerad.scalar(select(Regelfakta.forsta_ikraft)) == date(2027, 7, 1)
    with TestClient(app) as c:
        sida = c.get("/kommande?vy=ikraft").text
        assert "Skärpta villkor för friskolesektorn" in sida and "Juli 2027" in sida
        assert "Lagändringarna börjar gälla den 1 juli 2027." in sida


def test_utredningens_datum_raknas_inte(importerad):
    """JuU48: riksdagen säger "den dag som regeringen bestämmer"; utredningens datum får inte visas."""
    b = importerad.scalar(select(Beslut))
    b.sammanfattning = "Lagändringarna börjar gälla den dag som regeringen bestämmer."
    prop = next(d for d in b.dokument if d.typ == "prop")
    prop.sammanfattning = ""
    prop.avsnitt.append(Textavsnitt(
        ordning=len(prop.avsnitt), nr="11.1", rubrik="Ikraftträdande", niva=2,
        text="### Regeringens förslag\n\nLagändringarna ska träda i kraft den dag som regeringen bestämmer.\n\n"
             "### Utredningens förslag\n\nLagändringarna ska träda i kraft den 1 januari 2028.\n\n"
             "### Remissinstanserna\n\nStatskontoret , delar inte bedömningen att lagändringarna kan träda i kraft den 1 januari 2028."))
    rader = rf.ikraft(b)
    assert all(not r["datum"] for r in rader)
    assert rf.forsta_ikraft(rader) is None
    assert rf.forsta_ikraft(rader + [{"kalla": "prop", "datum": "2028-01-01", "mening": ""}]) is None
    rf.berakna(importerad, b)
    importerad.commit()
    with TestClient(app) as c:
        assert "Bestäms av regeringen" in c.get(f"/beslut/{b.id}").text


def test_mellanslag_fore_kommatecken():
    assert rf.meningar("Statskontoret , som anser detta .") == ["Statskontoret, som anser detta."]
