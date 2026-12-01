from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from beslutsdata.amnen import amne_for, utskott_for
from beslutsdata.auth import hasha_losenord, kontrollera_losenord
from beslutsdata.models import Beslut, Beslutspunkt
from beslutsdata.web.app import app


@pytest.fixture
def klient(importerad):
    # Lägg till ett beslut inom ett annat ämne, utan omröstning.
    organ = importerad.scalar(select(Beslut)).organ
    importerad.add(
        Beslut(organ=organ, kalla="test", extern_id="x1", typ="betänkande",
               titel="Aaa först i bokstavsordning", ansvarig="Justitieutskottet",
               beslutsdatum=date(2026, 6, 1), sammanfattning="Ett testbeslut om straff.")
    )
    # Ett kommande beslut (om två dagar) med en reservation, och ett vars datum passerat.
    kommande = Beslut(organ=organ, kalla="test", extern_id="k1", typ="betänkande",
                      titel="Kommande skolreform", ansvarig="Utbildningsutskottet",
                      beteckning="2026/27:UbU9", planerat_beslut=date.today() + timedelta(days=2))
    kommande.punkter = [
        Beslutspunkt(ordning=0, nummer="1", rubrik="Lagförslaget", reservationer=None),
        Beslutspunkt(ordning=1, nummer="2", rubrik="Betyg", reservationer="S, C"),
    ]
    importerad.add(kommande)
    importerad.add(Beslut(organ=organ, kalla="test", extern_id="k2", typ="betänkande",
                          titel="Gammalt planerat", ansvarig="Utbildningsutskottet",
                          planerat_beslut=date.today() - timedelta(days=3)))
    importerad.commit()
    with TestClient(app) as c:
        yield c


def registrera(c, namn="anna", losen="hemligt123"):
    return c.post("/registrera", data={"anvandarnamn": namn, "losenord": losen, "losenord2": losen})


def test_losenord():
    h = hasha_losenord("hemligt123")
    assert "hemligt123" not in h
    assert kontrollera_losenord("hemligt123", h)
    assert not kontrollera_losenord("fel", h)


def test_amnen():
    assert amne_for("Justitieutskottet") == "Brott och straff"
    assert amne_for("Okänd nämnd") == "Okänd nämnd"
    assert "Utbildningsutskottet" in utskott_for(["Skola och forskning"])


def test_sortering_api(klient):
    titlar = [b["titel"] for b in klient.get("/api/beslut?sortering=titel").json()["beslut"]]
    assert titlar == sorted(titlar)
    titlar_omv = [b["titel"] for b in klient.get("/api/beslut?sortering=titel_omv").json()["beslut"]]
    assert titlar_omv == list(reversed(titlar))
    assert klient.get("/api/beslut?sortering=hack").json()["sortering"] == "nyast"
    # Jämnast: beslutet med omröstningar först, beslutet utan omröstning sist.
    jamnast = [b["titel"] for b in klient.get("/api/beslut?sortering=jamnast").json()["beslut"]]
    assert jamnast == ["Skärpta villkor för friskolesektorn", "Aaa först i bokstavsordning"]


def test_filter_och_sok(klient):
    assert klient.get("/api/beslut?amne=Skola och forskning").json()["totalt"] == 1
    assert klient.get("/api/beslut?amne=Skola och forskning&amne=Brott och straff").json()["totalt"] == 2
    assert klient.get("/api/beslut?q=friskole").json()["totalt"] == 1
    assert klient.get("/api/beslut?q=finnsinte").json()["totalt"] == 0


def test_startsida(klient):
    sida = klient.get("/").text
    # Senaste beslutet lyfts fram med sammanfattning och partistapel.
    assert "Skärpta villkor för friskolesektorn" in sida
    assert "värdeöverföringsförbud" in sida
    assert 'class="partistapel"' in sida
    assert "Kommande omröstningar" in sida
    assert "Kommande skolreform" in sida
    assert "Nyheter" not in sida


def test_startsida_foljer_mina_amnen(klient):
    registrera(klient)
    klient.post("/profil", data={"amnen": ["Brott och straff"], "mitt_parti": "C"})
    sida = klient.get("/").text
    huvud = sida.split('class="panel huvudbeslut"')[1].split("</article>")[0]
    assert "Aaa först i bokstavsordning" in huvud
    assert "Fler beslut inom dina ämnen" not in sida  # bara ett beslut i ämnet


def test_registrera_logga_in_ut(klient):
    r = registrera(klient)
    assert r.status_code == 200 and "Min profil" in r.text
    assert "upptaget" in registrera(klient).text

    klient.post("/logga-ut")
    assert klient.get("/profil", follow_redirects=False).status_code == 303

    fel = klient.post("/logga-in", data={"anvandarnamn": "anna", "losenord": "fel"})
    assert "Fel användarnamn eller lösenord" in fel.text
    ok = klient.post("/logga-in", data={"anvandarnamn": "anna", "losenord": "hemligt123"}, follow_redirects=False)
    assert ok.status_code == 303
    assert klient.get("/profil").status_code == 200


def test_registrering_validering(klient):
    assert "minst 8 tecken" in registrera(klient, losen="kort").text
    r = klient.post("/registrera", data={"anvandarnamn": "bo", "losenord": "hemligt123", "losenord2": "hemligt123"})
    assert "3–40 tecken" in r.text


def test_installningar_styr_listan(klient):
    registrera(klient)
    klient.post("/profil", data={"sortering": "titel", "per_sida": 10,
                                  "amnen": ["Brott och straff"], "mitt_parti": "C"})

    sida = klient.get("/beslut").text
    assert '<option value="titel" selected' in sida
    assert "Aaa först" in sida and "friskolesektorn" not in sida
    assert "filtrerat på dina ämnen" in sida

    # Ett tomt amne= i URL:en visar alla och vinner över profilen.
    sida = klient.get("/beslut?amne=").text
    assert "friskolesektorn" in sida

    # Mitt parti markeras i röstningstabellen och som tagg.
    beslut_sida = klient.get("/beslut/1").text
    assert 'class="mitt"' in beslut_sida
    assert "C · JA" in klient.get("/beslut?amne=").text  # C röstade ja om vinstutdelning


def test_ogiltiga_installningar_ignoreras(klient):
    registrera(klient)
    klient.post("/profil", data={"sortering": "x", "per_sida": 7, "amnen": ["Påhittat"], "mitt_parti": "XYZ"})
    sida = klient.get("/profil").text
    assert '<option value="nyast" selected' in sida
    assert '<option value="25" selected' in sida
    assert "checked" not in sida


def test_spara_beslut(klient):
    assert klient.post("/beslut/1/spara", follow_redirects=False).headers["location"] == "/logga-in"
    registrera(klient)
    klient.post("/beslut/1/spara")
    assert "Sparade beslut (1)" in klient.get("/profil").text
    klient.post("/beslut/1/spara")
    assert "Sparade beslut (0)" in klient.get("/profil").text


def test_radera_konto(klient):
    registrera(klient)
    klient.post("/beslut/1/spara")
    klient.post("/profil/radera")
    r = klient.post("/logga-in", data={"anvandarnamn": "anna", "losenord": "hemligt123"})
    assert "Fel användarnamn" in r.text


def test_detaljsida_och_api(klient):
    sida = klient.get("/beslut/1").text
    assert "Förbud mot vinstutdelning" in sida
    assert "Socialdemokraterna" in sida
    assert klient.get("/beslut/999").status_code == 404
    d = klient.get("/api/beslut/1").json()
    assert d["amne"] == "Skola och forskning"
    v = d["punkter"][1]["voteringar"][0]
    assert (v["ja"], v["nej"]) == (199, 148)
    s = next(p for p in v["partier"] if p["parti"] == "S")
    assert s["majoritet"] == "Nej"


def test_kommande(klient):
    sida = klient.get("/kommande").text
    assert "Kommande skolreform" in sida
    assert "I övermorgon" in sida or "Kommande beslut" in sida
    assert "Väntad omröstning i 1 av 2 punkter" in sida
    assert "Gammalt planerat" not in sida  # datumet har passerat
    assert "friskolesektorn" not in sida  # redan beslutat
    # Ämnesfilter
    assert "Kommande skolreform" not in klient.get("/kommande?amne=Brott och straff").text
    # Kommande beslut syns inte i listan över fattade beslut
    assert "Kommande skolreform" not in klient.get("/beslut?amne=").text
    api = klient.get("/api/kommande").json()
    assert [b["titel"] for b in api] == ["Kommande skolreform"]
    assert api[0]["punkter"][1]["reservationer"] == "S, C"


def test_kommande_detaljsida_och_mitt_parti(klient):
    registrera(klient)
    klient.post("/profil", data={"mitt_parti": "C"})
    bid = klient.get("/api/kommande").json()[0]["id"]
    sida = klient.get(f"/beslut/{bid}").text
    assert "Planerat beslut" in sida and "Utskottets förslag" in sida
    assert 'class="partichip mitt"' in sida  # C markeras i reservationen
    assert 'class="partichip mitt"' in klient.get("/kommande").text


def test_nyheter_borttagna(klient):
    assert klient.get("/nyheter").status_code == 404
    assert klient.get("/api/nyheter").status_code == 404


def test_statistik(klient):
    sida = klient.get("/statistik").text
    for rubrik in ("Vem röstar med regeringen?", "Med regeringen – ämne för ämne", "Vem röstar socialdemokraterna med?",
                   "Regeringen förlorade", "Oväntade allianser", "Jämnaste omröstningarna", "Ett parti mot alla andra",
                   "Splittrade partier", "Visa alla partipar"):
        assert rubrik in sida, rubrik
    # Nyckeltalen och ringdiagrammen är borttagna.
    assert 'class="ring"' not in sida and "Hur partierna röstar" not in sida
    c = klient.get("/statistik?parti=C").text
    assert "Vem röstar centerpartiet med?" in c and 'class="partichip mitt" href="/statistik?parti=C' in c
    assert "Inga omröstningar matchar" in klient.get("/statistik?amne=Utrikes").text
    assert klient.get("/statistik?period=hack&amne=hack&parti=hack").status_code == 200


def test_med_regeringen(importerad):
    from beslutsdata.statistik import berakna

    d = berakna(importerad)
    assert d["regering"]["partier"] == ("M", "KD", "L")
    pct = {r["parti"]: r["pct"] for r in d["med_regeringen"]}
    assert pct["M"] == pct["KD"] == pct["L"] == 100.0
    assert pct["SD"] > pct["V"]
    assert any(r["amne"] == "Skola och forskning" for r in d["med_regeringen_amne"])
    assert d["lika_amne"]["Skola och forskning"][("SD", "M")] is not None


def test_statistik_berakningar(importerad):
    from beslutsdata.statistik import berakna

    d = berakna(importerad)
    s = next(r for r in d["per_parti"] if r["parti"] == "S")
    m = next(r for r in d["per_parti"] if r["parti"] == "M")
    assert d["antal_voteringar"] == 4
    assert s["antal"] == 4 and m["antal"] == 4
    assert d["samstammighet"][("M", "KD")] == 100.0
    assert d["samstammighet"][("S", "M")] == d["samstammighet"][("M", "S")]
    # Jämnaste omröstningen i UbU30 var vinstutdelningen, 199–148.
    assert (d["jamnaste"][0]["ja"], d["jamnaste"][0]["nej"]) == (199, 148)
    assert all(0 <= (r["vinnande_pct"] or 0) <= 100 for r in d["per_parti"])


def test_ledamoter(klient, importerad):
    from beslutsdata.ledamoter import berakna_alla
    from beslutsdata.models import Person

    # Testdatan saknar status – markera två som tjänstgörande.
    personer = importerad.scalars(select(Person).order_by(Person.id)).all()
    personer[0].status = "Tjänstgörande riksdagsledamot"
    personer[1].status = "Tjänstgörande riksdagsledamot"
    importerad.commit()

    assert "2 ledamöter" in klient.get("/ledamoter").text
    assert "349 ledamöter" in klient.get("/ledamoter?visa=alla").text
    assert "Inga ledamöter matchar" in klient.get("/ledamoter?visa=alla&q=finnsinte").text
    assert klient.get("/ledamoter?visa=alla&parti=V").text.count('class="rad ledrad') == 21

    stat = berakna_alla(importerad)
    assert all(v["antal"] == 4 for v in stat.values())
    # Partilösa kan inte rösta mot "sitt parti".
    partilosa = [p.id for p in personer if p.parti == "-"]
    assert partilosa and all(stat[pid]["avvikelser"] == 0 for pid in partilosa)
    # Någon C-ledamot röstade mot partiet i UbU30 (se statistiken "splittrade").
    assert sum(stat[p.id]["avvikelser"] for p in personer if p.parti == "C") >= 1

    p = personer[0]
    sida = klient.get(f"/ledamot/{p.id}").text
    assert p.namn in sida and "Senaste röster" in sida and "Röstade mot sitt parti" in sida
    assert klient.get("/ledamot/999999").status_code == 404


def test_partier(klient):
    assert "Centerpartiet" in klient.get("/partier").text
    sida = klient.get("/parti/c").text  # gemener fungerar också
    assert "Röstar oftast som" in sida and "Ensam mot alla andra partier" in sida
    assert klient.get("/parti/XX").status_code == 404
    # Partinamnen i beslutets röstningstabell länkar till partisidan.
    assert 'href="/parti/S"' in klient.get("/beslut/1").text


def test_toppmeny_och_startsida(klient):
    sida = klient.get("/").text
    meny = sida.split('<nav class="huvudnav"', 1)[1].split("</nav>", 1)[0]
    synliga, rull = meny.split('<details class="rullmeny">', 1)
    # Fyra val syns direkt, alla val finns i rullmenyn.
    assert [n for n in ("Start", "Beslut", "Kommande", "Lagar", "Regeringen", "Partier", "Ledamöter", "Statistik") if f">{n}<" in synliga] == \
        ["Beslut", "Kommande", "Lagar", "Regeringen"]
    for n in ("Start", "Beslut", "Kommande", "Lagar", "Regeringen", "Partier", "Ledamöter", "Statistik"):
        assert f">{n}</a>" in rull
    assert 'href="/" class="aktiv" aria-current="page"' in rull
    # Rullmenyn markeras när man står på en sida som bara finns där.
    assert '<summary class="aktiv">' in klient.get("/statistik").text
    assert '<summary class="">' in klient.get("/lagar").text
    # Ämnesraden är borttagen från startsidan.
    assert 'aria-label="Ämnen"' not in sida


def test_amnen_i_sidofalt(klient):
    start = klient.get("/").text
    assert 'class="panel amnesmeny"' in start and 'href="/beslut?amne=Skola%20och%20forskning"' in start
    lista = klient.get("/beslut?amne=Skola och forskning").text
    meny = lista.split('class="panel amnesmeny"', 1)[1].split("</section>", 1)[0]
    assert 'class="vald" aria-current="true"><span>Skola och forskning</span><span class="mono antal">1</span>' in meny
    assert "Visa alla" in meny
