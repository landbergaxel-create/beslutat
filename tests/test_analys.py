"""AI-förädlingen – med en låtsasklient i stället för Claude API."""
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from beslutsdata.analys import SCHEMA, analysera, analysera_saknade, slug, underlag
from beslutsdata.models import Analys, Beslut, Dokument, Tema, Textavsnitt
from beslutsdata.web.app import app

IKRAFT = (date.today() + timedelta(days=40)).isoformat()


def svar(data=None, stop_reason="end_turn"):
    data = data if data is not None else {
        "teman": ["Friskolor", "Vinster i välfärden", "  "],
        "ikrafttradande": [
            {"datum": IKRAFT, "beskrivning": "Huvuddelen av ändringarna börjar gälla.", "avsnitt": "10"},
            {"datum": "inte ett datum", "beskrivning": "Vissa delar senare.", "avsnitt": "10"},
        ],
        "ekonomi": {"sammanfattning": "Skolinspektionen får ökade kostnader.", "avsnitt": "11",
                    "poster": [{"belopp": "ca 20 miljoner kronor per år", "avser": "Skolinspektionen", "avsnitt": "11"},
                               {"belopp": "", "avser": "tom rad tas bort", "avsnitt": ""}]},
        "remiss": {"for": ["Skolverket", " "], "emot": ["Friskolornas riksförbund"], "kommentar": "De flesta tillstyrker.", "avsnitt": "6.2"},
        "berorda": ["Enskilda huvudmän"],
    }
    return SimpleNamespace(stop_reason=stop_reason, model="claude-opus-5-5",
                           content=[SimpleNamespace(type="text", text=json.dumps(data))])


class LatsasKlient:
    def __init__(self, *svaren):
        self.svaren = list(svaren)
        self.anrop = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.anrop.append(kw)
        return self.svaren.pop(0) if self.svaren else svar()


@pytest.fixture
def med_underlag(importerad):
    """Lägg till avsnitt om ikraftträdande, konsekvenser och remissinstanser i propositionen."""
    prop = importerad.scalar(select(Dokument).where(Dokument.typ == "prop"))
    n = len(prop.avsnitt)
    prop.avsnitt.append(Textavsnitt(ordning=n, nr="10", rubrik="Ikraftträdande- och övergångsbestämmelser", niva=1,
                                    text="Lagändringarna ska träda i kraft den 1 juli 2027."))
    prop.avsnitt.append(Textavsnitt(ordning=n + 1, nr="11", rubrik="Förslagens konsekvenser", niva=1,
                                    text="Kostnaderna för Skolinspektionen beräknas till ca 20 miljoner kronor per år."))
    prop.avsnitt.append(Textavsnitt(ordning=n + 2, nr="6.2", rubrik="Ett värdeöverföringsförbud", niva=2,
                                    text="### Regeringens förslag\n\nFörbud.\n\n### Remissinstanserna\n\nSkolverket tillstyrker.\n\n### Skälen för regeringens förslag\n\nSkäl."))
    importerad.commit()
    return importerad


def test_underlag_innehaller_ratt_avsnitt(med_underlag):
    b = med_underlag.scalar(select(Beslut))
    text = underlag(b)
    assert "[Proposition 2025/26:292 – avsnitt 10 Ikraftträdande" in text
    assert "ca 20 miljoner kronor" in text
    assert "Skolverket tillstyrker." in text and "Skäl." not in text  # bara remissblocket
    assert "[Proposition 2025/26:292 – Sammanfattning]" in text.replace("avsnitt Sammanfattning", "Sammanfattning")
    assert "Lagtext" not in text  # inte hela propositionen


def test_analysera_sparar_fakta_och_teman(med_underlag):
    b = med_underlag.scalar(select(Beslut))
    klient = LatsasKlient()
    a = analysera(med_underlag, b, klient)
    assert a.status == "klar"
    assert a.data["teman"] == ["Friskolor", "Vinster i välfärden"]
    assert [i["datum"] for i in a.data["ikrafttradande"]] == [IKRAFT, ""]  # ogiltigt datum rensat
    assert len(a.data["ekonomi"]["poster"]) == 1
    assert a.data["remiss"]["for"] == ["Skolverket"]
    assert a.forsta_ikraft == date.fromisoformat(IKRAFT)
    assert sorted(t.tema.namn for t in b.teman) == ["Friskolor", "Vinster i välfärden"]
    # Anropet: strukturerat svar, reservmodell vid avböjande, cachad systemprompt, befintliga teman.
    kw = klient.anrop[0]
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert kw["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in kw["betas"]
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "inga ännu" in kw["messages"][0]["content"]


def test_teman_ateranvands(med_underlag):
    b = med_underlag.scalar(select(Beslut))
    analysera(med_underlag, b, LatsasKlient())
    klient = LatsasKlient(svar({**json.loads(svar().content[0].text), "teman": ["friskolor", "Skolinspektionen"]}))
    analysera(med_underlag, b, klient)
    assert "Friskolor, Vinster i välfärden" in klient.anrop[0]["messages"][0]["content"]
    assert med_underlag.scalar(select(func.count(Tema.id))) == 3  # "friskolor" återanvände "Friskolor"
    assert slug("Vinster i välfärden") == "vinster-i-valfarden"


def test_avbojt_och_fel(med_underlag):
    b = med_underlag.scalar(select(Beslut))
    assert analysera(med_underlag, b, LatsasKlient(svar(stop_reason="refusal"))).status == "vägrad"
    trasig = SimpleNamespace(stop_reason="end_turn", model="x", content=[SimpleNamespace(type="text", text="{inte json")])
    a = analysera(med_underlag, b, LatsasKlient(trasig))
    assert a.status == "fel" and "Ogiltigt svar" in a.fel


def test_analysera_saknade_hoppar_over_klara(med_underlag):
    klient = LatsasKlient()
    assert analysera_saknade(med_underlag, 10, klient=klient)["klar"] == 1
    assert analysera_saknade(med_underlag, 10, klient=klient) == {"klar": 0, "fel": 0, "vägrad": 0, "tom": 0}
    assert len(klient.anrop) == 1


def test_beslut_utan_underlag(importerad):
    organ = importerad.scalar(select(Beslut)).organ
    b = Beslut(organ=organ, kalla="test", extern_id="x", typ="betänkande", titel="Utan dokument")
    b.dokument = [Dokument(extern_id="d", typ="bet", titel="Bet", text_hamtad=True)]
    importerad.add(b)
    importerad.commit()
    klient = LatsasKlient()
    assert analysera(importerad, b, klient).status == "tom"
    assert klient.anrop == []


def test_sidorna_visar_analysen(med_underlag):
    b = med_underlag.scalar(select(Beslut))
    analysera(med_underlag, b, LatsasKlient())
    with TestClient(app) as c:
        sida = c.get(f"/beslut/{b.id}").text
        assert "Fakta om beslutet" in sida and "Utdraget med AI" in sida
        assert "ca 20 miljoner kronor per år" in sida and "Friskolornas riksförbund" in sida
        assert 'href="/tema/friskolor"' in sida
        assert "?avsnitt=" in sida  # länk till källan i propositionen
        tema = c.get("/tema/friskolor").text
        assert "Skärpta villkor för friskolesektorn" in tema and "Vinster i välfärden" in tema  # närliggande
        assert c.get("/tema/finns-inte").status_code == 404
        assert "Friskolor" in c.get("/teman").text
        ikraft = c.get("/kommande?vy=ikraft").text
        assert "Skärpta villkor för friskolesektorn" in ikraft and "Huvuddelen av ändringarna" in ikraft
        assert "Inga planerade beslut" in c.get("/kommande").text or "Kommande omröstningar" in c.get("/kommande").text
