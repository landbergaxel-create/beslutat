"""Budget-sidan och /api/budget/... mot en låtsas-Kolada (inget nätverk).

Exempeldatan i fixtures/kolada_urval.json är ett utdrag ur Kolada API v3.
"""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from beslutsdata.budget import kolada, statsbudget
from beslutsdata.web.app import app

from .conftest import FIXTURES

URVAL = json.loads((FIXTURES / "kolada_urval.json").read_text(encoding="utf-8"))


def _datapunkter(kpis: str, years: str, units: str | None) -> list[dict]:
    yrs = URVAL["years"]
    out = []
    for k in kpis.split(","):
        for u, vals in URVAL["data"].get(k, {}).items():
            if units and u not in units.split(","):
                continue
            for y in years.split(","):
                if y in yrs and vals[yrs.index(y)] is not None:
                    out.append({"values": [{"gender": "T", "value": vals[yrs.index(y)]}],
                                "kpi": k, "period": int(y), "municipality": u})
    return out


def _kolada(request: httpx.Request) -> httpx.Response:
    delar = request.url.path.removeprefix("/v3/").split("/")
    if delar == ["municipality"]:
        rader = URVAL["units"]
    elif delar == ["kpi"]:
        rader = URVAL["kpis"]
    elif delar[:2] == ["data", "kpi"] and len(delar) == 5:   # data/kpi/{k}/year/{y}
        rader = _datapunkter(delar[2], delar[4], None)
    elif delar[:2] == ["data", "kpi"] and len(delar) == 7:   # data/kpi/{k}/municipality/{u}/year/{y}
        rader = _datapunkter(delar[2], delar[6], delar[4])
    else:
        return httpx.Response(404)
    return httpx.Response(200, json={"values": rader, "next_url": None})


@pytest.fixture
def klient(db, tmp_path, monkeypatch):
    monkeypatch.setattr(kolada, "transport", httpx.MockTransport(_kolada))
    monkeypatch.setattr(kolada, "CACHE_PATH", tmp_path / "kolada.sqlite")
    csv = tmp_path / "statsbudget.csv"
    csv.write_text("ar;utgiftsomrade_nr;utgiftsomrade;typ;belopp_mkr;kalla\n"
                   "2025;1;Testområde A;budget;1 234,5;test\n2024;1;Testområde A;budget;1000;test\n", encoding="utf-8")
    monkeypatch.setattr(statsbudget, "CSV_PATH", csv)
    with TestClient(app) as c:
        yield c


def test_sidan_finns_i_menyn(klient):
    r = klient.get("/budget")
    assert r.status_code == 200
    assert '<a href="/budget" class="aktiv">Budget</a>' in r.text
    assert "/static/budget.js" in r.text and "/static/budget.css" in r.text
    assert 'href="/budget"' in klient.get("/kommande").text


def test_kommuner_och_regioner(klient):
    r = klient.get("/api/budget/units?type=K").json()
    assert len(r["units"]) == 8 and r["riket"]["id"] == "0000"
    assert r["units"][0]["title"] == "Göteborg"  # sorterat på namn
    r = klient.get("/api/budget/units?type=L").json()
    assert [u["id"] for u in r["units"]] == ["0012", "0001", "0003", "0014"]  # Riket ej med


def test_nyckeltal(klient):
    cur = klient.get("/api/budget/curated?type=K").json()
    assert cur[0]["id"] == "N01951" and cur[0]["title"] == "Invånare totalt, antal" and cur[0]["default"]
    assert [k["id"] for k in klient.get("/api/budget/kpis?type=L&q=soliditet").json()] == ["N63007"]
    assert klient.get("/api/budget/kpis?type=K&q=invånare").json()[0]["id"] == "N01951"  # typ A syns för båda


def test_data(klient):
    d = klient.get("/api/budget/data?type=K&kpis=N00901,N03007&years=2024,2025").json()
    assert d["N00901"]["0180"] == {"2024": 17.98, "2025": 18.22}
    assert "0001" not in d.get("N00901", {}) and "0000" in d["N00901"]
    d = klient.get("/api/budget/data?type=L&kpis=N01951&years=2025").json()
    assert set(d["N01951"]) == {"0000", "0001", "0003", "0012", "0014"}


def test_profil(klient):
    u = klient.get("/api/budget/unit/0180?years=2022,2023,2024,2025").json()
    assert u["unit"]["title"] == "Stockholm" and u["data"]["N03106"]["0180"]["2022"] == 44.05
    assert u["data"]["N03106"]["0000"]["2025"] == 39.33
    assert klient.get("/api/budget/unit/9999").status_code == 404


def test_ogiltiga_parametrar(klient):
    assert klient.get("/api/budget/data?type=K&kpis=DROP TABLE").status_code == 400
    assert klient.get("/api/budget/units?type=X").status_code == 422
    assert klient.get("/api/budget/unit/abc").status_code == 400


def test_kolada_nere_ger_502(klient, monkeypatch):
    monkeypatch.setattr(kolada, "transport", httpx.MockTransport(lambda r: httpx.Response(503)))
    assert klient.get("/api/budget/units?type=K").status_code == 502


def test_statsbudget(klient):
    sb = klient.get("/api/budget/statsbudget").json()
    assert sb[0] == {"ar": "2025", "nr": "1", "namn": "Testområde A", "typ": "budget", "belopp_mkr": 1234.5, "kalla": "test"}
