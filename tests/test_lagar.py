"""Lagar som ändras, Lagrådet och EU-rätt – regelbaserat ur propositionen."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from beslutsdata import regelfakta as rf
from beslutsdata.models import Beslut, Lagandring, Regelfakta, Textavsnitt
from beslutsdata.web.app import app


def test_tolka_lag():
    assert rf.tolka_lag("lag om ändring i utlänningslagen (2005:716)") == {
        "namn": "utlänningslagen", "sfs": "2005:716", "typ": "ändring", "nyckel": "2005-716",
        "rubrik": "lag om ändring i utlänningslagen (2005:716)"}
    assert rf.tolka_lag("lag om ändring i brottsbalken")["sfs"] == "1962:700"
    # En ändringslag räknas till lagen den ändrar.
    assert rf.tolka_lag("lag om ändring i lagen (2025:1415) om ändring i brottsbalken")["nyckel"] == "1962-700"
    assert rf.tolka_lag("lag om upphävande av lagen (1991:1137) om rättspsykiatrisk undersökning")["typ"] == "upphävande"
    ny = rf.tolka_lag("mottagandelag")
    assert ny["typ"] == "ny" and ny["sfs"] is None and ny["nyckel"] == "mottagandelag"
    # "(2026:000)" betyder att lagen saknar nummer ännu.
    assert rf.tolka_lag("lag om ändring i lagen (2026:000) om bistånd")["sfs"] is None


@pytest.mark.parametrize("text, namn, url", [
    ("direktiv (EU) 2022/2555", "direktiv (EU) 2022/2555", "https://eur-lex.europa.eu/eli/dir/2022/2555/oj"),
    ("förordning (EU) 2016/679", "förordning (EU) 2016/679", "https://eur-lex.europa.eu/eli/reg/2016/679/oj"),
    ("förordning (EG) nr 1907/2006", "förordning (EG) 1907/2006", "https://eur-lex.europa.eu/eli/reg/2006/1907/oj"),
    ("förordning (EU) nr 910/2014", "förordning (EU) 910/2014", "https://eur-lex.europa.eu/eli/reg/2014/910/oj"),
    ("direktiv 92/43/EEG", "direktiv 92/43/EEG", "https://eur-lex.europa.eu/eli/dir/1992/43/oj"),
])
def test_eu_akter(text, namn, url):
    assert rf._eu_akt(rf._EU_AKT.search("enligt " + text + " om")) == (namn, url)


LAGRADET = {
    "kritiskt": "Lagrådet avstyrker lagförslagen i deras helhet. Regeringen följer delvis Lagrådets synpunkter.",
    "utan_erinran": "Lagrådet lämnar förslagen utan erinran.",
    "foljer_delvis": "Regeringen följer delvis Lagrådets synpunkter och förslag, som behandlas i avsnitt 5.",
    "foljer_i_huvudsak": "Regeringen följer i huvudsak Lagrådets synpunkter, som behandlas i avsnitt 6.",
    "foljer": "Regeringen följer Lagrådets synpunkter, som behandlas i avsnitt 7.",
}


@pytest.mark.parametrize("status", LAGRADET)
def test_lagradet(importerad, status):
    b = importerad.scalar(select(Beslut))
    prop = next(d for d in b.dokument if d.typ == "prop")
    prop.avsnitt.append(Textavsnitt(
        ordning=len(prop.avsnitt), nr="3", rubrik="Ärendet och dess beredning", niva=1,
        text="Promemorian har remissbehandlats.\n\n### Lagrådet\n\nRegeringen beslutade den 13 maj 2026 att inhämta "
             "Lagrådets yttrande över de lagförslag som finns i bilaga 4 . Lagrådets yttrande finns i bilaga 5 . "
             + LAGRADET[status] + "\n\n### Nästa rubrik\n\nAnnat."))
    lr = rf.lagradet(b)
    assert lr["status"] == status and lr["avsnitt"] == "3"
    assert not any("bilaga" in m for m in lr["meningar"])  # rutinmeningarna visas inte


def test_lagradet_inte_hort(importerad):
    b = importerad.scalar(select(Beslut))
    prop = next(d for d in b.dokument if d.typ == "prop")
    prop.avsnitt.append(Textavsnitt(ordning=len(prop.avsnitt), nr="3", rubrik="Ärendet", niva=1,
                                    text="Lagförslaget är författningstekniskt och även i övrigt av sådan beskaffenhet att "
                                         "Lagrådets hörande skulle sakna betydelse. Regeringen har därför inte inhämtat Lagrådets yttrande."))
    assert rf.lagradet(b)["status"] == "inte_hort"


def test_lagar_eu_och_sidor(importerad):
    b = importerad.scalar(select(Beslut))
    prop = next(d for d in b.dokument if d.typ == "prop")
    prop.sammanfattning = (prop.sammanfattning or "") + "\n\nFörslagen genomför Europaparlamentets och rådets direktiv (EU) 2022/2555."
    n = len(prop.avsnitt)
    prop.avsnitt += [
        Textavsnitt(ordning=n, nr="2.1", rubrik="Förslag till lag om ändring i skollagen (2010:800)", niva=2, text="..."),
        Textavsnitt(ordning=n + 1, nr="2.2", rubrik="Förslag till lag om friskolor", niva=2, text="..."),
        Textavsnitt(ordning=n + 2, nr="5", rubrik="Skäl", niva=1,
                    text="Enligt direktiv (EU) 2022/2555 och direktiv (EU) 2022/2555 samt förordning (EU) 2016/679 gäller ..."),
        Textavsnitt(ordning=n + 3, nr="3", rubrik="Ärendet och dess beredning", niva=1,
                    text="### Lagrådet\n\nLagrådet lämnar förslagen utan erinran."),
    ]
    importerad.commit()
    assert [(la["namn"], la["typ"]) for la in rf.lagar(b)] == [("skollagen", "ändring"), ("lag om friskolor", "ny")]
    e = rf.eu(b)
    assert e["genomfor"] and "direktiv (EU) 2022/2555" in e["mening"]
    assert e["akter"][0] == {"namn": "direktiv (EU) 2022/2555", "antal": 2, "url": "https://eur-lex.europa.eu/eli/dir/2022/2555/oj"}

    rf.berakna(importerad, b)
    importerad.commit()
    rf.berakna(importerad, b)  # omräkning ger inga dubbletter
    importerad.commit()
    assert importerad.scalar(select(Regelfakta.eu_genomfor)) is True
    assert len(importerad.scalars(select(Lagandring)).all()) == 2

    with TestClient(app) as c:
        sida = c.get(f"/beslut/{b.id}").text
        assert "Lagar, Lagrådet och EU" in sida and 'href="/lag/2010-800"' in sida
        assert "Inga invändningar" in sida and "Genomför EU-rätt" in sida
        assert "skollagen (2010:800)" in c.get("/lagar").text and "Lag om friskolor" in c.get("/lagar").text
        assert "skollagen" in c.get("/lagar?q=skol").text and "skollagen" not in c.get("/lagar?q=brott").text
        lag = c.get("/lag/2010-800").text
        assert "Skärpta villkor för friskolesektorn" in lag and "https://lagen.nu/2010:800" in lag
        assert c.get("/lag/finns-inte").status_code == 404
        assert "Inga invändningar" in c.get("/lagar?vy=lagradet").text
        eu = c.get("/lagar?vy=eu").text
        assert "Genomför EU-rätt" in eu and "eli/dir/2022/2555" in eu
        assert c.get("/lagar?vy=hack").status_code == 200
        # Nya lagar samlas på en egen sida med ikraftträdande, Lagrådet och EU.
        nya = c.get("/nya-lagar").text
        assert 'href="/nya-lagar" class="aktiv"' in nya
        assert "Lag om friskolor" in nya and "skollagen" not in nya
        assert "Väntar på riksdagens beslut" in nya or "2026" in nya
        assert "Börjar gälla 1 juli 2027" in nya and "Inga invändningar" in nya and "Genomför EU-rätt" in nya
        assert "Lag om friskolor" in c.get("/nya-lagar?amne=Skola och forskning").text
        assert "Inga nya lagar" in c.get("/nya-lagar?amne=Utrikes").text
