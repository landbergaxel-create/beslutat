"""Webbplats + JSON-API."""
from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.sessions import SessionMiddleware

from ..amnen import AMNEN, amne_for, utskott_for
from ..auth import hasha_losenord, kontrollera_losenord
from ..config import HTTPS_ONLY, SECRET_KEY
from ..db import SessionLocal, init_db
from ..models import (
    STANDARDINSTALLNINGAR,
    Anvandare,
    Beslut,
    Beslutspunkt,
    Analys,
    BeslutTema,
    Dokument,
    Lagandring,
    Person,
    Rost,
    Regelfakta,
    SparatBeslut,
    Tema,
    Textavsnitt,
    Votering,
)
from ..sok import TYPER as SOKTYPER
from ..sok import TYPNAMN, markera, rakna, sok
from ..sok import utdrag as _sok_utdrag

HAR = Path(__file__).parent
SVERIGE = ZoneInfo("Europe/Stockholm")


@asynccontextmanager
async def livscykel(_app):
    init_db()
    if os.environ.get("AUTO_UPPDATERA") == "1":
        from ..uppdatering import starta_bakgrundsjobb

        starta_bakgrundsjobb()
    yield


app = FastAPI(title="Politiska beslut", lifespan=livscykel)
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie="session",
    same_site="lax",
    https_only=HTTPS_ONLY,
    max_age=60 * 60 * 24 * 30,
)
app.mount("/static", StaticFiles(directory=HAR / "static"), name="static")
mallar = Jinja2Templates(directory=HAR / "templates")


# --- Konstanter --------------------------------------------------------------

def _narmast_votering():
    """Minsta skillnad ja–nej bland beslutets voteringar (för 'jämnast först')."""
    return (
        select(func.min(func.abs(Votering.ja - Votering.nej)))
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .where(Beslutspunkt.beslut_id == Beslut.id)
        .correlate(Beslut)
        .scalar_subquery()
    )


SORTERINGAR = {
    "nyast": ("Nyast först", lambda: [Beslut.beslutsdatum.desc().nulls_last(), Beslut.id.desc()]),
    "aldst": ("Äldst först", lambda: [Beslut.beslutsdatum.asc().nulls_last(), Beslut.id]),
    "jamnast": ("Jämnast röstning", lambda: [_narmast_votering().asc().nulls_last(), Beslut.beslutsdatum.desc().nulls_last()]),
    "titel": ("Titel A–Ö", lambda: [Beslut.titel.asc()]),
    "titel_omv": ("Titel Ö–A", lambda: [Beslut.titel.desc()]),
    "utskott": ("Utskott", lambda: [Beslut.ansvarig.asc(), Beslut.beslutsdatum.desc().nulls_last()]),
    "beteckning": ("Beteckning", lambda: [Beslut.beteckning.asc()]),
}
# Klickbara kolumnrubriker: kolumn -> (första klick, andra klick)
KOLUMNSORTERING = {
    "datum": ("nyast", "aldst"),
    "titel": ("titel", "titel_omv"),
    "utskott": ("utskott", "utskott"),
    "beteckning": ("beteckning", "beteckning"),
    "rostning": ("jamnast", "jamnast"),
}
PER_SIDA_VAL = [10, 25, 50, 100]
PARTIER = ["S", "SD", "M", "V", "C", "KD", "MP", "L"]
PARTINAMN = {
    "S": "Socialdemokraterna", "SD": "Sverigedemokraterna", "M": "Moderaterna",
    "V": "Vänsterpartiet", "C": "Centerpartiet", "KD": "Kristdemokraterna",
    "MP": "Miljöpartiet", "L": "Liberalerna", "-": "Partilösa",
}
ROSTTYPER = ["Ja", "Nej", "Avstår", "Frånvarande"]
MANADER = ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


# --- Mallfilter --------------------------------------------------------------

def _kort_datum(d) -> str:
    if d is None:
        return ""
    if isinstance(d, datetime):
        d = d.replace(tzinfo=timezone.utc).astimezone(SVERIGE)
        return f"{d.day} {MANADER[d.month - 1]} {d:%H:%M}"
    return f"{d.day} {MANADER[d.month - 1]} {d.year}"


def _utdrag(text: str | None, langd: int = 260) -> str:
    """Första stycket, avkortat vid ett ordslut."""
    if not text:
        return ""
    forsta = text.split("\n\n")[0].strip()
    if len(forsta) <= langd:
        return forsta
    return forsta[:langd].rsplit(" ", 1)[0].rstrip(",.;:") + " …"


def _textblock(text_: str | None, q: str = "") -> Markup:
    """Avsnittstext -> HTML. Block åtskiljs av tom rad; "### " = underrubrik;
    rader som börjar med • eller – blir punkter. Sökträffar markeras."""
    ut = []
    for block in (text_ or "").split("\n\n"):
        block = block.strip()
        if not block:
            continue
        if block.startswith("### "):
            ut.append(f'<h4 class="underrubrik">{markera(block[4:], q)}</h4>')
        elif block[:1] in ("•", "–", "-") and len(block) > 2:
            ut.append(f'<p class="listpunkt">{markera(block[1:].strip(), q)}</p>')
        else:
            ut.append(f"<p>{markera(block, q)}</p>")
    return Markup("\n".join(ut))


def _datumtext(iso: str) -> str:
    """"2027-07-01" -> "1 juli 2027" """
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    return f"{d.day} {MANADER_LANGA[d.month - 1]} {d.year}"


def _markera_belopp(mening: str) -> Markup:
    """Fetstil på beloppen i en mening."""
    from ..regelfakta import _BELOPP

    return Markup(_BELOPP.sub(lambda m: f"<strong>{m.group(0)}</strong>", str(Markup.escape(mening))))


mallar.env.filters["markera_belopp"] = _markera_belopp
mallar.env.tests["search"] = lambda text, monster: bool(re.search(monster, text or ""))
mallar.env.filters["slugga"] = lambda t: __import__("beslutsdata.analys", fromlist=["slug"]).slug(t or "")
mallar.env.filters["kort_datum"] = _kort_datum
mallar.env.filters["datumtext"] = _datumtext
mallar.env.filters["textblock"] = _textblock
mallar.env.filters["markera"] = markera
mallar.env.filters["sokutdrag"] = lambda t, q, n=300: _sok_utdrag(t, q, n)
mallar.env.filters["utdrag"] = _utdrag
mallar.env.globals["partinamn"] = PARTINAMN


# --- Beroenden ---------------------------------------------------------------

def get_db():
    with SessionLocal() as s:
        yield s


def inloggad(request: Request, db: Session = Depends(get_db)) -> Anvandare | None:
    uid = request.session.get("uid")
    if uid is None:
        return None
    anv = db.get(Anvandare, uid)
    if anv is None:
        request.session.clear()
    return anv


def kraver_inloggning(anv: Anvandare | None = Depends(inloggad)) -> Anvandare:
    if anv is None:
        raise HTTPException(status_code=303, headers={"Location": "/logga-in"})
    return anv


def flash(request: Request, text: str) -> None:
    request.session["flash"] = text


def visa(request: Request, mall: str, anv: Anvandare | None, **ctx):
    return mallar.TemplateResponse(
        request,
        mall,
        {"anv": anv, "flash": request.session.pop("flash", None), "aktiv": "", **ctx},
    )


# --- Röstningsdata -----------------------------------------------------------

def _jamnaste(db: Session, beslut_ids: list[int]) -> dict[int, tuple[Votering, Beslutspunkt]]:
    """{beslut_id: (votering, punkt)} – den jämnaste voteringen per beslut."""
    if not beslut_ids:
        return {}
    rader = db.execute(
        select(Votering, Beslutspunkt)
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .where(Beslutspunkt.beslut_id.in_(beslut_ids))
    ).all()
    bast: dict[int, tuple[Votering, Beslutspunkt]] = {}
    for v, p in rader:
        nu = bast.get(p.beslut_id)
        if nu is None or abs(v.ja - v.nej) < abs(nu[0].ja - nu[0].nej):
            bast[p.beslut_id] = (v, p)
    return bast


def _partisammanstallning(db: Session, votering_ids: list[int]) -> dict[int, list[dict]]:
    """{votering_id: [{parti, Ja, Nej, Avstår, Frånvarande, majoritet}, ...]}"""
    if not votering_ids:
        return {}
    rader = db.execute(
        select(Rost.votering_id, Rost.parti, Rost.rost, func.count())
        .where(Rost.votering_id.in_(votering_ids))
        .group_by(Rost.votering_id, Rost.parti, Rost.rost)
    ).all()
    tab: dict[int, dict[str, dict]] = defaultdict(dict)
    for vid, parti, rost, antal in rader:
        rad = tab[vid].setdefault(parti or "-", {"parti": parti or "-", **{r: 0 for r in ROSTTYPER}})
        rad[rost] = rad.get(rost, 0) + antal

    def ordning(rad):
        p = rad["parti"]
        return (PARTIER.index(p) if p in PARTIER else len(PARTIER), p)

    resultat = {}
    for vid, partier in tab.items():
        lista = sorted(partier.values(), key=ordning)
        for rad in lista:
            rostande = {r: rad[r] for r in ("Ja", "Nej", "Avstår")}
            rad["majoritet"] = max(rostande, key=rostande.get) if any(rostande.values()) else "Frånvarande"
        resultat[vid] = lista
    return resultat


def _segment(partier: list[dict], mitt_parti: str) -> list[dict]:
    """Stapel med ett segment per parti och röst: ja-partier först, nej-partier sist."""
    totalt = sum(r[k] for r in partier for k in ROSTTYPER) or 1
    ja = sorted((r for r in partier if r["Ja"]), key=lambda r: -r["Ja"])
    nej = sorted((r for r in partier if r["Nej"]), key=lambda r: r["Nej"])
    ovr = sum(r["Avstår"] + r["Frånvarande"] for r in partier)

    def seg(r, rost):
        n = r[rost]
        etikett = (f"{r['parti']} {n}" if r["parti"] != "-" else str(n)) if n / totalt > 0.04 else ""
        return {"etikett": etikett, "bredd": 100 * n / totalt, "rost": rost.lower(),
                "mitt": r["parti"] == mitt_parti, "titel": f"{PARTINAMN.get(r['parti'], r['parti'])}: {n} {rost.lower()}"}

    segs = [seg(r, "Ja") for r in ja]
    if ovr:
        segs.append({"etikett": "", "bredd": 100 * ovr / totalt, "rost": "ovrigt", "mitt": False,
                     "titel": f"{ovr} avstod eller frånvarande"})
    segs += [seg(r, "Nej") for r in nej]
    return segs


def _partiets_rost(partier: list[dict], parti: str) -> str | None:
    for r in partier:
        if r["parti"] == parti:
            return r["majoritet"]
    return None


def _kort(db: Session, beslut: list[Beslut], mitt_parti: str, med_segment: bool = False) -> list[dict]:
    """Förbereder beslut för visning: ämne, utdrag och jämnaste voteringen."""
    jamnast = _jamnaste(db, [b.id for b in beslut])
    partier = _partisammanstallning(db, [v.id for v, _ in jamnast.values()]) if (mitt_parti or med_segment) else {}
    kort = []
    for b in beslut:
        v_p = jamnast.get(b.id)
        rad = {"b": b, "amne": amne_for(b.ansvarig), "votering": None}
        if v_p:
            v, p = v_p
            tot = (v.ja + v.nej + v.avstar + v.franvarande) or 1
            pt = partier.get(v.id, [])
            rad["votering"] = {
                "v": v,
                "punkt": p,
                "ja_pct": 100 * v.ja / tot,
                "nej_pct": 100 * v.nej / tot,
                "mitt": _partiets_rost(pt, mitt_parti) if mitt_parti else None,
                "segment": _segment(pt, mitt_parti) if med_segment else [],
            }
        kort.append(rad)
    return kort


def _sparade_id(db: Session, anv: Anvandare | None) -> set[int]:
    if anv is None:
        return set()
    return set(db.scalars(select(SparatBeslut.beslut_id).where(SparatBeslut.anvandare_id == anv.id)))


def _amnen_i_databasen(db: Session) -> list[str]:
    finns = set(db.scalars(select(Beslut.ansvarig).where(Beslut.ansvarig.is_not(None)).distinct()))
    return [a for a, utskott in AMNEN.items() if finns.intersection(utskott)]


# --- Startsida ---------------------------------------------------------------

@app.get("/")
def start(request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    mina_amnen = anv.installning("amnen") if anv else []
    mitt_parti = anv.installning("mitt_parti") if anv else ""

    fraga = (
        select(Beslut).where(Beslut.beslutsdatum.is_not(None))
        .order_by(Beslut.beslutsdatum.desc(), Beslut.id.desc()).limit(6)
    )
    beslut = []
    if mina_amnen:
        beslut = db.scalars(fraga.where(Beslut.ansvarig.in_(utskott_for(mina_amnen)))).all()
    filtrerat = bool(beslut)
    if not beslut:
        beslut = db.scalars(fraga).all()

    # Lyft fram ett beslut där det röstades, så att partistapeln blir meningsfull.
    med_votering = _jamnaste(db, [b.id for b in beslut])
    beslut = sorted(beslut, key=lambda b: b.id not in med_votering)  # stabil sortering
    kort = _kort(db, beslut[:1], mitt_parti, med_segment=True) + _kort(db, beslut[1:], mitt_parti)
    huvud = kort[0] if kort else None
    if huvud:
        huvud["punkter"] = [p.rubrik for p in huvud["b"].punkter if p.rubrik][:4]
        huvud["antal_punkter"] = len(huvud["b"].punkter)

    alla_amnen = _amnen_i_databasen(db)
    chips = [a for a in mina_amnen if a in alla_amnen] + [a for a in alla_amnen if a not in mina_amnen]

    return visa(
        request, "start.html", anv,
        aktiv="start",
        huvud=huvud,
        ovriga=kort[1:],
        filtrerat=filtrerat,
        mina_amnen=mina_amnen,
        chips=chips[:8],
        mitt_parti=mitt_parti,
        kommande=_kommande_per_dag(db.scalars(_kommande_fraga().limit(8)).all()),
        antal_kommande=db.scalar(select(func.count(Beslut.id)).where(*_kommande_villkor())) or 0,
        totalt=db.scalar(select(func.count(Beslut.id)).where(Beslut.beslutsdatum.is_not(None))) or 0,
        sparade=_sparade_id(db, anv),
    )


# --- Beslutslista ------------------------------------------------------------

def _sok(db: Session, request: Request, anv: Anvandare | None, bara_beslutade: bool = True) -> dict:
    """Läser sökparametrar; saknade värden tas från användarens inställningar."""
    qp = request.query_params

    q = qp.get("q", "").strip()
    if "amne" in qp:
        amnen = [a for a in qp.getlist("amne") if a]
    else:
        amnen = anv.installning("amnen") if anv else []
    period = qp.get("period", "")
    sortering = qp.get("sortering") or (anv.installning("sortering") if anv else "nyast")
    if sortering not in SORTERINGAR:
        sortering = "nyast"
    try:
        per_sida = int(qp.get("per_sida") or (anv.installning("per_sida") if anv else 25))
    except ValueError:
        per_sida = 25
    per_sida = per_sida if per_sida in PER_SIDA_VAL else 25
    try:
        sida = max(1, int(qp.get("sida", 1)))
    except ValueError:
        sida = 1

    villkor = [Beslut.beslutsdatum.is_not(None)] if bara_beslutade else []
    if q:
        monster = f"%{q}%"
        villkor.append(or_(Beslut.titel.ilike(monster), Beslut.sammanfattning.ilike(monster), Beslut.beteckning.ilike(monster)))
    if amnen:
        villkor.append(Beslut.ansvarig.in_(utskott_for(amnen)))
    if period:
        villkor.append(Beslut.period == period)

    totalt = db.scalar(select(func.count(Beslut.id)).where(*villkor)) or 0
    rader = db.scalars(
        select(Beslut).where(*villkor).order_by(*SORTERINGAR[sortering][1]())
        .offset((sida - 1) * per_sida).limit(per_sida)
    ).all()
    return {
        "q": q, "amnen": amnen, "period": period, "sortering": sortering,
        "per_sida": per_sida, "sida": sida, "sidor": max(1, math.ceil(totalt / per_sida)),
        "totalt": totalt, "rader": rader,
    }


def _alternativ(db: Session) -> dict:
    return {
        "alla_amnen": _amnen_i_databasen(db),
        "perioder": db.scalars(
            select(Beslut.period).where(Beslut.period.is_not(None)).distinct().order_by(Beslut.period.desc())
        ).all(),
        "sorteringar": {k: v[0] for k, v in SORTERINGAR.items()},
        "per_sida_val": PER_SIDA_VAL,
        "partier": PARTIER,
    }


@app.get("/beslut")
def lista(request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    sok = _sok(db, request, anv)
    mitt_parti = anv.installning("mitt_parti") if anv else ""

    def lank(**andra) -> str:
        """URL med nuvarande sökning, med vissa parametrar ändrade.

        Ett tomt `amne=` betyder uttryckligen "alla ämnen" (åsidosätter profilen).
        """
        amnen = andra.pop("amnen", sok["amnen"])
        p = {k: sok[k] for k in ("q", "period", "sortering", "per_sida")}
        p["sida"] = 1
        p.update(andra)
        par = [(k, v) for k, v in p.items() if v not in ("", None)]
        par += [("amne", a) for a in amnen] if amnen else [("amne", "")]
        return "/beslut?" + urlencode(par)

    def kolumnlank(kolumn: str) -> tuple[str, str]:
        forsta, andra = KOLUMNSORTERING[kolumn]
        if sok["sortering"] == forsta:
            return lank(sortering=andra), "▼" if forsta in ("nyast", "jamnast") else "▲"
        if sok["sortering"] == andra:
            return lank(sortering=forsta), "▲" if andra == "aldst" else "▼"
        return lank(sortering=forsta), ""

    return visa(
        request, "lista.html", anv,
        aktiv="beslut", **sok, **_alternativ(db),
        kort=_kort(db, sok["rader"], mitt_parti),
        mitt_parti=mitt_parti,
        lank=lank, kolumnlank=kolumnlank, sparade=_sparade_id(db, anv),
    )


# --- Kommande beslut ---------------------------------------------------------

VECKODAGAR = ["måndag", "tisdag", "onsdag", "torsdag", "fredag", "lördag", "söndag"]
MANADER_LANGA = ["januari", "februari", "mars", "april", "maj", "juni", "juli",
                 "augusti", "september", "oktober", "november", "december"]


def _kommande_villkor():
    return [Beslut.beslutsdatum.is_(None), Beslut.planerat_beslut >= date.today()]


def _kommande_fraga():
    return (
        select(Beslut).where(*_kommande_villkor())
        .options(selectinload(Beslut.punkter))
        .order_by(Beslut.planerat_beslut, Beslut.beteckning)
    )


def _dagrubrik(d: date) -> str:
    idag = date.today()
    if d == idag:
        return "I dag"
    if (d - idag).days == 1:
        return "I morgon"
    return f"{VECKODAGAR[d.weekday()].capitalize()} {d.day} {MANADER_LANGA[d.month - 1]}"


def _kommande_per_dag(beslut: list[Beslut]) -> list[dict]:
    """Grupperar kommande beslut per planerat datum."""
    dagar: dict[date, list[dict]] = {}
    for b in beslut:
        reservationer = sorted(
            {p for punkt in b.punkter if punkt.reservationer for p in punkt.reservationer.split(", ")},
            key=lambda p: (PARTIER.index(p) if p in PARTIER else 99, p),
        )
        dagar.setdefault(b.planerat_beslut, []).append({
            "b": b,
            "amne": amne_for(b.ansvarig),
            "antal_punkter": len(b.punkter),
            "omstridda": sum(1 for punkt in b.punkter if punkt.reservationer),
            "reservationer": reservationer,
        })
    return [{"datum": d, "rubrik": _dagrubrik(d), "beslut": lista} for d, lista in dagar.items()]


def _ikraft(db: Session, amnen: list[str]) -> list[dict]:
    """Beslut som börjar gälla, från 30 dagar bakåt och framåt, grupperade per månad.
    Datum från de regelbaserade faktan; en AI-analys går före om den finns."""
    from datetime import timedelta

    fran = date.today() - timedelta(days=30)
    villkor = [Beslut.ansvarig.in_(utskott_for(amnen))] if amnen else []
    poster: dict[int, dict] = {}
    for rf, b in db.execute(
        select(Regelfakta, Beslut).join(Beslut, Beslut.id == Regelfakta.beslut_id)
        .where(Regelfakta.forsta_ikraft >= fran, *villkor)
    ).all():
        poster[b.id] = {"b": b, "datum": rf.forsta_ikraft, "meningar": [r["mening"] for r in rf.ikraft[:1]]}
    for a, b in db.execute(
        select(Analys, Beslut).join(Beslut, Beslut.id == Analys.beslut_id)
        .where(Analys.status == "klar", Analys.forsta_ikraft >= fran, *villkor)
    ).all():
        poster[b.id] = {"b": b, "datum": a.forsta_ikraft,
                        "meningar": [i["beskrivning"] for i in a.data.get("ikrafttradande", [])[:2]]}
    manader: dict[tuple[int, int], dict] = {}
    for p in sorted(poster.values(), key=lambda p: (p["datum"], p["b"].beteckning or "")):
        d = p["datum"]
        m = manader.setdefault((d.year, d.month), {"rubrik": f"{MANADER_LANGA[d.month - 1].capitalize()} {d.year}", "beslut": []})
        m["beslut"].append({**p, "amne": amne_for(p["b"].ansvarig), "passerat": d < date.today()})
    return list(manader.values())


@app.get("/kommande")
def kommande(request: Request, vy: str = "omrostningar", db: Session = Depends(get_db), anv=Depends(inloggad)):
    qp = request.query_params
    if "amne" in qp:
        amnen = [a for a in qp.getlist("amne") if a]
    else:
        amnen = anv.installning("amnen") if anv else []
    fraga = _kommande_fraga()
    if amnen:
        fraga = fraga.where(Beslut.ansvarig.in_(utskott_for(amnen)))
    beslut = db.scalars(fraga).all()

    vy = "ikraft" if vy == "ikraft" else "omrostningar"

    def lank(nya_amnen: list[str]) -> str:
        p = [("amne", a) for a in nya_amnen] or [("amne", "")]
        return "/kommande?" + urlencode(([("vy", vy)] if vy == "ikraft" else []) + p)

    return visa(
        request, "kommande.html", anv,
        aktiv="kommande", vy=vy,
        manader=_ikraft(db, amnen) if vy == "ikraft" else [],
        dagar=_kommande_per_dag(beslut),
        antal=len(beslut),
        amnen=amnen,
        alla_amnen=_amnen_i_databasen(db),
        lank=lank,
        mitt_parti=anv.installning("mitt_parti") if anv else "",
        sparade=_sparade_id(db, anv),
    )


@app.get("/api/kommande")
def api_kommande(db: Session = Depends(get_db)):
    return [
        {
            **_beslut_json(b),
            "planerat_beslut": b.planerat_beslut.isoformat(),
            "punkter": [{"nummer": p.nummer, "rubrik": p.rubrik, "reservationer": p.reservationer} for p in b.punkter],
        }
        for b in db.scalars(_kommande_fraga()).all()
    ]


# --- Statistik -------------------------------------------------------------

# Sekventiell skala (en nyans, ljus -> mörk) för värmekartor 0–100 %.
VARMESKALA = ["#F1F5FD", "#D6E2FA", "#B4CBF4", "#92B1EC", "#6F97E3", "#1F5FD1"]


def _varme(pct: float | None) -> dict:
    if pct is None:
        return {"bg": "transparent", "text": "var(--dampad)"}
    steg = min(len(VARMESKALA) - 1, int(pct / 100 * len(VARMESKALA)))
    return {"bg": VARMESKALA[steg], "text": "#FFFFFF" if steg == len(VARMESKALA) - 1 else "#18202E"}


def _ring(delar: list[tuple[str, float | None]]) -> list[dict]:
    """Ringdiagram: cirkelns omkrets är 100, start klockan 12, 2 px mellanrum."""
    delar = [(k, v) for k, v in delar if v]
    segment, start = [], 0.0
    for klass, pct in delar:
        langd = max(pct - (0.9 if len(delar) > 1 else 0), 0.1)
        segment.append({"klass": klass, "dash": f"{langd:.2f} {100 - langd:.2f}", "offset": f"{25 - start:.2f}"})
        start += pct
    return segment


@app.get("/statistik")
def statistik_sida(request: Request, period: str = "", amne: str = "", parti: str = "",
                   db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..statistik import statistik, tillkannagivanden

    perioder = db.scalars(
        select(Beslut.period).where(Beslut.period.is_not(None), Beslut.beslutsdatum.is_not(None))
        .distinct().order_by(Beslut.period.desc())
    ).all()
    period = period if period in perioder else ""
    amne = amne if amne in AMNEN else ""
    markerat = parti if parti in PARTIER else (anv.installning("mitt_parti") if anv and "parti" not in request.query_params else "")

    data = statistik(db, period or None, amne or None)
    pp = data["per_parti"]
    jamfor = markerat or "S"
    return visa(
        request, "statistik.html", anv,
        aktiv="statistik",
        d=data,
        period=period, amne=amne, markerat=markerat, jamfor=jamfor,
        perioder=perioder, alla_amnen=_amnen_i_databasen(db), partier=PARTIER,
        med_regeringen=sorted(data["med_regeringen"], key=lambda r: (r["i_regeringen"], -(r["pct"] or 0))),
        franvaro=sorted(pp, key=lambda r: -(r["franvaro_pct"] or 0)),
        avvikelse=sorted(pp, key=lambda r: -(r["avvikelse_pct"] or 0)),
        max_franvaro=max([r["franvaro_pct"] or 0 for r in pp] + [1]),
        max_avvikelse=max([r["avvikelse_pct"] or 0 for r in pp] + [1]),
        varme=_varme,
        tillkannagivanden=tillkannagivanden(db, period or None, amne or None),
        max_majoritet=max([m["antal"] for m in data["majoriteter"]] + [1]),
    )


# --- Ledamöter och partier ----------------------------------------------------

def _ar_aktiv(p: Person) -> bool:
    return "tjänstgörande" in (p.status or "").lower()


@app.get("/ledamoter")
def ledamoter(request: Request, q: str = "", parti: str = "", valkrets: str = "", sortering: str = "namn",
              urval: str = Query("aktiva", alias="visa"), db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..ledamoter import alla

    stat = alla(db)
    personer = db.scalars(select(Person).where(Person.id.in_(list(stat)))).all()
    valkretsar = sorted({p.valkrets for p in personer if p.valkrets})
    rader = [
        {"p": p, "s": stat[p.id], "aktiv": _ar_aktiv(p)}
        for p in personer
        if (urval == "alla" or _ar_aktiv(p))
        and (not parti or p.parti == parti)
        and (not valkrets or p.valkrets == valkrets)
        and (not q or q.lower() in p.namn.lower())
    ]
    sorteringar = {
        "namn": ("Namn", lambda r: r["p"].namn.split()[-1] + " " + r["p"].namn),
        "narvaro": ("Lägst närvaro", lambda r: (r["s"]["narvaro_pct"] or 0)),
        "avvikelser": ("Flest röster mot partiet", lambda r: -r["s"]["avvikelser"]),
        "antal": ("Flest omröstningar", lambda r: -r["s"]["antal"]),
    }
    sortering = sortering if sortering in sorteringar else "namn"
    rader.sort(key=sorteringar[sortering][1])
    return visa(
        request, "ledamoter.html", anv,
        aktiv="ledamoter", rader=rader, q=q, parti=parti, valkrets=valkrets, visa_val=urval,
        sortering=sortering, sorteringar={k: v[0] for k, v in sorteringar.items()},
        partier=PARTIER, valkretsar=valkretsar, mitt_parti=anv.installning("mitt_parti") if anv else "",
    )


@app.get("/ledamot/{person_id}")
def ledamot(person_id: int, request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..ledamoter import alla, roster_for

    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(404, "Ledamoten finns inte")
    s = alla(db).get(person.id)
    roster = roster_for(db, person)
    amnen: dict[str, Counter] = defaultdict(Counter)
    for r in roster:
        if r["amne"]:
            amnen[r["amne"]][r["rost"]] += 1
    tot = s["antal"] if s else 0
    return visa(
        request, "ledamot.html", anv,
        aktiv="ledamoter", person=person, s=s, aktiv_ledamot=_ar_aktiv(person),
        alder=(date.today().year - person.fodd_ar) if person.fodd_ar else None,
        ringdata=_ring([(k, 100 * s[n] / tot) for k, n in (("ja", "ja"), ("nej", "nej"), ("avstar", "avstar"), ("franvarande", "franvarande"))]) if tot else [],
        avvikelser=[r for r in roster if r["avviker"]],
        som_parti=Counter(r["parti"] for r in roster if r["parti"]).most_common(),
        senaste=roster[:25],
        amnen=sorted(
            ({"amne": a, "antal": sum(c.values()), "ja": c["Ja"], "nej": c["Nej"], "avstar": c["Avstår"], "franv": c["Frånvarande"]}
             for a, c in amnen.items()),
            key=lambda x: -x["antal"],
        ),
    )


@app.get("/partier")
def partier_sida(request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..ledamoter import alla
    from ..statistik import statistik

    data = statistik(db)
    stat = alla(db)
    aktiva = Counter(p.parti for p in db.scalars(select(Person).where(Person.id.in_(list(stat)))) if _ar_aktiv(p))
    kort = [{**r, "ledamoter": aktiva.get(r["parti"], 0),
             "ring": _ring([("ja", r["ja_pct"]), ("nej", r["nej_pct"]), ("avstar", r["avstar_pct"])])}
            for r in data["per_parti"]]
    return visa(request, "partier.html", anv, aktiv="partier", kort=kort,
                mitt_parti=anv.installning("mitt_parti") if anv else "")


@app.get("/parti/{kod}")
def parti_sida(kod: str, request: Request, period: str = "", db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..ledamoter import alla
    from ..statistik import statistik

    kod = kod.upper()
    if kod not in PARTIER:
        raise HTTPException(404, "Partiet finns inte")
    perioder = db.scalars(
        select(Beslut.period).where(Beslut.period.is_not(None), Beslut.beslutsdatum.is_not(None))
        .distinct().order_by(Beslut.period.desc())
    ).all()
    period = period if period in perioder else ""
    data = statistik(db, period or None)
    r = next(x for x in data["per_parti"] if x["parti"] == kod)
    stat = alla(db)
    ledamoter_i_partiet = sorted(
        ({"p": p, "s": stat[p.id]} for p in db.scalars(select(Person).where(Person.id.in_(list(stat)), Person.parti == kod))
         if _ar_aktiv(p)),
        key=lambda x: (-x["s"]["avvikelser"], x["p"].namn),
    )
    return visa(
        request, "parti.html", anv,
        aktiv="partier", kod=kod, r=r, d=data, period=period, perioder=perioder,
        ringdata=_ring([("ja", r["ja_pct"]), ("nej", r["nej_pct"]), ("avstar", r["avstar_pct"])]),
        nara=sorted(({"parti": b, "pct": data["samstammighet"][(kod, b)]} for b in PARTIER if b != kod),
                    key=lambda x: -(x["pct"] or 0)),
        amnen=sorted(({"amne": a["amne"], "antal": a["antal"], "pct": a["partier"][kod]} for a in data["per_amne"]),
                     key=lambda x: -(x["pct"] or 0)),
        ensam=[e for e in data["ensam"] if e["parti"] == kod][:10],
        splittrade=[s for s in data["splittrade"] if s["parti"] == kod][:10],
        ledamoter=ledamoter_i_partiet,
    )


# --- Regeringen: departement och statsråd ------------------------------------------

@app.get("/regeringen")
def regeringen(request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    rader = db.execute(
        select(Dokument.departement, Dokument.statsrad, Beslut)
        .join(Beslut, Beslut.id == Dokument.beslut_id)
        .where(Dokument.departement.is_not(None), Dokument.typ.in_(("prop", "skr")))
        .order_by(Beslut.beslutsdatum.desc().nulls_first())
    ).all()
    departement: dict[str, dict] = {}
    for dep, statsrad, b in rader:
        d = departement.setdefault(dep, {"namn": dep, "statsrad": Counter(), "beslut": [], "kommande": 0})
        if statsrad:
            d["statsrad"][statsrad] += 1
        if not any(x.id == b.id for x in d["beslut"]):
            d["beslut"].append(b)
            if not b.beslutsdatum:
                d["kommande"] += 1
    lista = sorted(departement.values(), key=lambda d: -len(d["beslut"]))
    return visa(request, "regeringen.html", anv, aktiv="regeringen", departement=lista,
                max_antal=max([len(d["beslut"]) for d in lista] + [1]))


# --- Lagar, Lagrådet och EU-rätt -------------------------------------------------------

LAGVYER = {"lagar": "Lagar som ändras", "lagradet": "Lagrådets granskning", "eu": "EU-rätt"}
LAGTYPER = {"ändring": "Ändras", "ny": "Ny lag", "upphävande": "Upphävs"}


@app.get("/lagar")
def lagar_sida(request: Request, vy: str = "lagar", q: str = "", db: Session = Depends(get_db), anv=Depends(inloggad)):
    from ..regelfakta import LAGRADET_STATUS

    vy = vy if vy in LAGVYER else "lagar"
    data: dict = {}
    if vy == "lagar":
        fraga = (select(Lagandring.nyckel, func.min(Lagandring.namn), func.min(Lagandring.sfs),
                        func.count(func.distinct(Lagandring.beslut_id)), func.max(Beslut.beslutsdatum))
                 .join(Beslut, Beslut.id == Lagandring.beslut_id)
                 .where(Lagandring.typ != "ny").group_by(Lagandring.nyckel))
        if q.strip():
            fraga = fraga.where(Lagandring.namn.ilike(f"%{q.strip()}%"))
        rader = db.execute(fraga.order_by(func.count(func.distinct(Lagandring.beslut_id)).desc(), func.min(Lagandring.namn))).all()
        data["lagar"] = [{"nyckel": n, "namn": namn, "sfs": sfs, "antal": a, "senast": d} for n, namn, sfs, a, d in rader]
        data["nya"] = db.execute(
            select(Lagandring, Beslut).join(Beslut, Beslut.id == Lagandring.beslut_id)
            .where(Lagandring.typ == "ny").order_by(Beslut.beslutsdatum.desc().nulls_first()).limit(30)
        ).all()
        data["max_antal"] = max([r["antal"] for r in data["lagar"]] + [1])
    else:
        villkor = Regelfakta.lagradet_status.is_not(None) if vy == "lagradet" else Regelfakta.eu.is_not(None)
        rader = db.execute(
            select(Regelfakta, Beslut).join(Beslut, Beslut.id == Regelfakta.beslut_id).where(villkor)
            .order_by(Beslut.beslutsdatum.desc().nulls_first())
        ).all()
        if vy == "lagradet":
            ordning = list(LAGRADET_STATUS)
            data["fordelning"] = Counter(r.lagradet_status for r, _ in rader)
            data["kritiska"] = [(r, b) for r, b in rader if r.lagradet_status in ("kritiskt", "foljer_inte")]
            data["ovriga"] = [(r, b) for r, b in rader if r.lagradet_status not in ("kritiskt", "foljer_inte")]
            data["ordning"] = [k for k in ordning if data["fordelning"][k]]
            data["statustext"] = LAGRADET_STATUS
        else:
            data["genomfor"] = [(r, b) for r, b in rader if r.eu_genomfor]
            akter: dict[str, dict] = {}
            for r, b in rader:
                for a in r.eu.get("akter", []):
                    if a["antal"] >= 2:
                        x = akter.setdefault(a["namn"], {**a, "beslut": []})
                        x["beslut"].append(b)
            data["akter"] = sorted(akter.values(), key=lambda a: (-len(a["beslut"]), a["namn"]))[:30]
    return visa(request, "lagar.html", anv, aktiv="lagar", vy=vy, vyer=LAGVYER, q=q, lagtyper=LAGTYPER, **data)


MANADSNAMN = ["januari", "februari", "mars", "april", "maj", "juni", "juli",
               "augusti", "september", "oktober", "november", "december"]


@app.get("/nya-lagar")
def nya_lagar(request: Request, amne: str = "", db: Session = Depends(get_db), anv=Depends(inloggad)):
    """Alla nya lagar (inte ändringar), nyast först. Lagar som väntar på beslut visas överst."""
    amne = amne if amne in AMNEN else ""
    fraga = (select(Lagandring, Beslut).join(Beslut, Beslut.id == Lagandring.beslut_id)
             .where(Lagandring.typ == "ny")
             .order_by(Beslut.beslutsdatum.desc().nulls_first(), Beslut.planerat_beslut, Lagandring.id))
    if amne:
        fraga = fraga.where(Beslut.ansvarig.in_(utskott_for([amne])))
    rader = db.execute(fraga).all()
    ids = {b.id for _, b in rader}
    regel = {r.beslut_id: r for r in db.scalars(select(Regelfakta).where(Regelfakta.beslut_id.in_(ids)))}
    dep = dict(db.execute(select(Dokument.beslut_id, Dokument.departement)
                          .where(Dokument.beslut_id.in_(ids), Dokument.typ == "prop", Dokument.departement.is_not(None))).all())
    grupper: dict[str, list] = {}
    for la, b in rader:
        rubrik = (f"{MANADSNAMN[b.beslutsdatum.month - 1].capitalize()} {b.beslutsdatum.year}"
                  if b.beslutsdatum else "Väntar på riksdagens beslut")
        grupper.setdefault(rubrik, []).append({"lag": la, "b": b, "regel": regel.get(b.id), "departement": dep.get(b.id),
                                               "amne": amne_for(b.ansvarig)})
    return visa(request, "nya_lagar.html", anv, aktiv="nya_lagar", grupper=grupper, antal=len(rader),
                amne=amne, alla_amnen=_amnen_i_databasen(db))


@app.get("/lag/{nyckel}")
def lag_sida(nyckel: str, request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    rader = db.execute(
        select(Lagandring, Beslut).join(Beslut, Beslut.id == Lagandring.beslut_id)
        .where(Lagandring.nyckel == nyckel)
        .order_by(Beslut.beslutsdatum.desc().nulls_first(), Beslut.planerat_beslut)
    ).all()
    if not rader:
        raise HTTPException(404, "Lagen finns inte i databasen")
    lag = rader[0][0]
    sedda, beslut = set(), []
    for la, b in rader:
        if b.id not in sedda:
            sedda.add(b.id)
            beslut.append((la, b))
    return visa(request, "lag.html", anv, aktiv="lagar", lag=lag, beslut=beslut, lagtyper=LAGTYPER,
                regel={r.beslut_id: r for r in db.scalars(select(Regelfakta).where(Regelfakta.beslut_id.in_(sedda)))})


# --- Teman -------------------------------------------------------------------------

@app.get("/teman")
def teman_sida(request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    rader = db.execute(
        select(Tema, func.count(BeslutTema.id)).join(BeslutTema, BeslutTema.tema_id == Tema.id)
        .group_by(Tema.id).order_by(func.count(BeslutTema.id).desc(), Tema.namn)
    ).all()
    return visa(request, "teman.html", anv, aktiv="beslut", teman=rader)


@app.get("/tema/{slug}")
def tema_sida(slug: str, request: Request, db: Session = Depends(get_db), anv=Depends(inloggad)):
    tema = db.scalar(select(Tema).where(Tema.slug == slug))
    if tema is None:
        raise HTTPException(404, "Temat finns inte")
    beslut = db.scalars(
        select(Beslut).join(BeslutTema, BeslutTema.beslut_id == Beslut.id).where(BeslutTema.tema_id == tema.id)
        .order_by(Beslut.beslutsdatum.desc().nulls_first(), Beslut.planerat_beslut)
    ).all()
    mitt_parti = anv.installning("mitt_parti") if anv else ""
    # Närliggande teman: de som oftast förekommer på samma beslut.
    ids = [b.id for b in beslut]
    nara = db.execute(
        select(Tema, func.count(BeslutTema.id)).join(BeslutTema, BeslutTema.tema_id == Tema.id)
        .where(BeslutTema.beslut_id.in_(ids), Tema.id != tema.id)
        .group_by(Tema.id).order_by(func.count(BeslutTema.id).desc()).limit(8)
    ).all() if ids else []
    fattade = [b for b in beslut if b.beslutsdatum]
    return visa(
        request, "tema.html", anv, aktiv="beslut", tema=tema, nara=nara,
        kommande=[b for b in beslut if not b.beslutsdatum],
        kort=_kort(db, fattade, mitt_parti), mitt_parti=mitt_parti, sparade=_sparade_id(db, anv),
    )


# --- Dokument: läsläge och sök ---------------------------------------------------

@app.get("/dokument/{dokument_id}")
def dokument_sida(dokument_id: int, request: Request, q: str = "", kap: int = 0, avsnitt: int | None = None,
                  db: Session = Depends(get_db), anv=Depends(inloggad)):
    d = db.scalar(select(Dokument).where(Dokument.id == dokument_id)
                  .options(selectinload(Dokument.avsnitt), selectinload(Dokument.beslut)))
    if d is None or not d.avsnitt:
        raise HTTPException(404, "Dokumentet finns inte eller saknar text")
    q = q.strip()
    kapitel = _kapitel(d.avsnitt, dela=d.typ != "debatt")
    kap = min(max(kap, 0), len(kapitel) - 1)
    traffar = {a.id: rakna(a.rubrik + " " + a.text, q) for a in d.avsnitt} if q else {}
    kap_for = {a.id: i for i, k in enumerate(kapitel) for a in k}
    if avsnitt is not None:  # länk till ett visst avsnitt (t.ex. från beslutssidan)
        kap = next((kap_for[a.id] for a in d.avsnitt if a.ordning == avsnitt), kap)
    totalt = sum(traffar.values())
    # Börja på första kapitlet med träffar om inget kapitel valts.
    if q and "kap" not in request.query_params and avsnitt is None and totalt:
        kap = next(i for i, k in enumerate(kapitel) if any(traffar.get(a.id) for a in k))
    kap_traffar = [sum(traffar.get(a.id, 0) for a in k) for k in kapitel]
    forra = max((i for i in range(kap) if kap_traffar[i]), default=None)
    nasta = min((i for i in range(kap + 1, len(kapitel)) if kap_traffar[i]), default=None)
    return visa(
        request, "dokument.html", anv,
        aktiv="beslut", d=d, q=q, kap=kap, kapitel=kapitel, aktuellt=kapitel[kap],
        traffar=traffar, totalt=totalt, kap_for=kap_for, kap_traffar=kap_traffar,
        forra=forra, nasta=nasta, typnamn=TYPNAMN,
    )


@app.get("/sok")
def sok_sida(request: Request, q: str = "", period: str = "", amne: str = "", sortering: str = "relevans",
             sida: int = 1, db: Session = Depends(get_db), anv=Depends(inloggad)):
    valda = [t for t in request.query_params.getlist("typ") if t in SOKTYPER] or list(SOKTYPER)
    perioder = db.scalars(
        select(Beslut.period).where(Beslut.period.is_not(None)).distinct().order_by(Beslut.period.desc())
    ).all()
    period = period if period in perioder else ""
    amne = amne if amne in AMNEN else ""
    sida = max(1, sida)
    grupper, totalt = sok(db, q, valda, period or None, amne or None,
                          "nyast" if sortering == "nyast" else "relevans", sida)
    per_sida = 15

    def lank(**andra) -> str:
        p = [("q", q), ("period", period), ("amne", amne), ("sortering", sortering)]
        p = [(k, andra.pop(k)) if k in andra else (k, v) for k, v in p]
        p += [("typ", t) for t in valda] + list(andra.items())
        return "/sok?" + urlencode([(k, v) for k, v in p if v not in ("", None)])

    return visa(
        request, "sok.html", anv,
        aktiv="", q=q, grupper=grupper, totalt=totalt, valda=valda, soktyper=SOKTYPER,
        period=period, perioder=perioder, amne=amne, alla_amnen=_amnen_i_databasen(db),
        sortering=sortering, sida=sida, sidor=max(1, math.ceil(totalt / per_sida)), lank=lank,
        typnamn=TYPNAMN,
    )


# --- Detaljsida --------------------------------------------------------------

def _kapitel(avsnitt: list[Textavsnitt], dela: bool = True, max_tecken: int | None = None) -> list[list[Textavsnitt]]:
    """Delar ett dokuments avsnitt i kapitel: varje avsnitt på nivå 1 börjar ett nytt.
    Stora propositioner blir då läsbara kapitel för kapitel i stället för en enorm sida."""
    if not dela:
        return [list(avsnitt)] if avsnitt else []
    kapitel: list[list[Textavsnitt]] = []
    for a in avsnitt:
        if not kapitel or a.niva == 1:
            kapitel.append([a])
        else:
            kapitel[-1].append(a)
    # Mycket stora kapitel delas vid underavsnitten (nivå 2), så att sidorna laddar snabbt.
    uppdelade: list[list[Textavsnitt]] = []
    for k in kapitel:
        grans = KAPITEL_MAX_TECKEN if max_tecken is None else max_tecken
        if grans <= 0 or sum(len(a.text) for a in k) <= grans or not any(a.niva == 2 for a in k[1:]):
            uppdelade.append(k)
            continue
        for a in k:
            if not uppdelade or a is k[0] or a.niva == 2:
                uppdelade.append([a])
            else:
                uppdelade[-1].append(a)
    return uppdelade


KAPITEL_MAX_TECKEN = 60_000


def _flikar(beslut: Beslut) -> list[dict]:
    dok = beslut.dokument
    flikar = [{"kod": "beslutet", "namn": "Beslutet", "antal": f"{len(beslut.punkter)} punkter" if beslut.punkter else ""}]
    huvud = next((d for d in dok if d.typ in ("prop", "skr")), None)
    if huvud:
        flikar.append({"kod": "proposition", "namn": "Propositionen" if huvud.typ == "prop" else "Skrivelsen", "antal": ""})
    if any(d.typ == "bet" and d.avsnitt for d in dok):
        flikar.append({"kod": "betankande", "namn": "Betänkandet", "antal": ""})
    debatt = next((d for d in dok if d.typ == "debatt" and d.avsnitt), None)
    if debatt:
        flikar.append({"kod": "debatt", "namn": "Debatten", "antal": f"{len(debatt.avsnitt)} inlägg"})
    mot = [d for d in dok if d.typ == "mot"]
    if mot:
        flikar.append({"kod": "motioner", "namn": "Motioner", "antal": str(len(mot))})
    return flikar


def _kallankar(beslut: Beslut) -> dict[str, str]:
    """{avsnittsnummer: länk} för propositionen, så att AI-uppgifter kan länka till källan."""
    huvud = next((d for d in beslut.dokument if d.typ in ("prop", "skr") and d.avsnitt), None)
    if huvud is None:
        return {}
    return {a.nr: f"/dokument/{huvud.id}?avsnitt={a.ordning}#a{a.ordning}" for a in huvud.avsnitt if a.nr}


@app.get("/beslut/{beslut_id}")
def detalj(beslut_id: int, request: Request, flik: str = "beslutet", db: Session = Depends(get_db), anv=Depends(inloggad)):
    beslut = db.scalar(
        select(Beslut)
        .where(Beslut.id == beslut_id)
        .options(selectinload(Beslut.punkter).selectinload(Beslutspunkt.voteringar), selectinload(Beslut.organ),
                 selectinload(Beslut.dokument).selectinload(Dokument.avsnitt))
    )
    if beslut is None:
        raise HTTPException(404, "Beslutet finns inte")
    flikar = _flikar(beslut)
    if flik not in {f["kod"] for f in flikar}:
        flik = "beslutet"
    typ_for_flik = {"proposition": ("prop", "skr"), "betankande": ("bet",), "debatt": ("debatt",)}
    aktuellt = next((d for d in beslut.dokument if d.typ in typ_for_flik.get(flik, ())), None)
    mitt_parti = anv.installning("mitt_parti") if anv else ""
    vids = [v.id for p in beslut.punkter for v in p.voteringar]
    tabeller = _partisammanstallning(db, vids)
    analys = db.scalar(select(Analys).where(Analys.beslut_id == beslut.id, Analys.status == "klar"))
    regel = db.scalar(select(Regelfakta).where(Regelfakta.beslut_id == beslut.id))
    return visa(
        request, "beslut.html", anv,
        analys=analys.data if analys else None,
        regel=regel if regel and (regel.ikraft or regel.belopp or regel.remiss) else None,
        lagfakta=regel if regel and (regel.lagradet or regel.eu) else None,
        lagandringar=db.scalars(select(Lagandring).where(Lagandring.beslut_id == beslut.id).order_by(Lagandring.id)).all(),
        kalla=_kallankar(beslut),
        teman=[bt.tema for bt in beslut.teman],
        aktiv="beslut" if beslut.beslutsdatum else "kommande",
        flikar=flikar, flik=flik, dok=aktuellt,
        kapitel=_kapitel(aktuellt.avsnitt, max_tecken=0) if aktuellt and flik in ("proposition", "betankande") else [],
        typnamn=TYPNAMN,
        beslut=beslut,
        amne=amne_for(beslut.ansvarig),
        partitabeller=tabeller,
        vids=vids,
        segment={vid: _segment(t, mitt_parti) for vid, t in tabeller.items()},
        mitt_parti=mitt_parti,
        ar_sparad=beslut.id in _sparade_id(db, anv),
    )


@app.post("/beslut/{beslut_id}/spara")
def vaxla_sparad(beslut_id: int, request: Request, db: Session = Depends(get_db), anv=Depends(kraver_inloggning)):
    if db.get(Beslut, beslut_id) is None:
        raise HTTPException(404)
    befintlig = db.scalar(
        select(SparatBeslut).where(SparatBeslut.anvandare_id == anv.id, SparatBeslut.beslut_id == beslut_id)
    )
    if befintlig:
        db.delete(befintlig)
    else:
        db.add(SparatBeslut(anvandare_id=anv.id, beslut_id=beslut_id))
    db.commit()
    tillbaka = request.headers.get("referer") or f"/beslut/{beslut_id}"
    return RedirectResponse(tillbaka, status_code=303)


# --- Konton ------------------------------------------------------------------

ANVANDARNAMN_RE = re.compile(r"^[A-Za-z0-9_.\-åäöÅÄÖ]{3,40}$")


@app.get("/registrera")
def registrera_sida(request: Request, anv=Depends(inloggad)):
    return visa(request, "konto.html", anv, lage="registrera", fel=None, anvandarnamn="")


@app.post("/registrera")
def registrera(
    request: Request,
    anvandarnamn: str = Form(...),
    losenord: str = Form(...),
    losenord2: str = Form(...),
    db: Session = Depends(get_db),
):
    anvandarnamn = anvandarnamn.strip()
    fel = None
    if not ANVANDARNAMN_RE.match(anvandarnamn):
        fel = "Användarnamnet ska vara 3–40 tecken (bokstäver, siffror, . _ -)."
    elif len(losenord) < 8:
        fel = "Lösenordet måste vara minst 8 tecken."
    elif losenord != losenord2:
        fel = "Lösenorden matchar inte."
    if fel is None:
        anv = Anvandare(
            anvandarnamn=anvandarnamn,
            losenord_hash=hasha_losenord(losenord),
            installningar=dict(STANDARDINSTALLNINGAR),
        )
        db.add(anv)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            fel = "Användarnamnet är upptaget."
    if fel:
        return visa(request, "konto.html", None, lage="registrera", fel=fel, anvandarnamn=anvandarnamn)
    request.session.clear()
    request.session["uid"] = anv.id
    flash(request, f"Välkommen, {anv.anvandarnamn}! Välj dina ämnen och ditt parti nedan.")
    return RedirectResponse("/profil", status_code=303)


@app.get("/logga-in")
def logga_in_sida(request: Request, anv=Depends(inloggad)):
    return visa(request, "konto.html", anv, lage="logga-in", fel=None, anvandarnamn="")


@app.post("/logga-in")
def logga_in(
    request: Request,
    anvandarnamn: str = Form(...),
    losenord: str = Form(...),
    db: Session = Depends(get_db),
):
    anv = db.scalar(select(Anvandare).where(Anvandare.anvandarnamn == anvandarnamn.strip()))
    if anv is None or not kontrollera_losenord(losenord, anv.losenord_hash):
        return visa(
            request, "konto.html", None, lage="logga-in",
            fel="Fel användarnamn eller lösenord.", anvandarnamn=anvandarnamn,
        )
    request.session.clear()
    request.session["uid"] = anv.id
    return RedirectResponse("/", status_code=303)


@app.post("/logga-ut")
def logga_ut(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# --- Profil ------------------------------------------------------------------

@app.get("/profil")
def profil(request: Request, db: Session = Depends(get_db), anv=Depends(kraver_inloggning)):
    sparade = db.scalars(
        select(Beslut)
        .join(SparatBeslut, SparatBeslut.beslut_id == Beslut.id)
        .where(SparatBeslut.anvandare_id == anv.id)
        .order_by(SparatBeslut.skapad.desc())
    ).all()
    return visa(
        request, "profil.html", anv,
        aktiv="profil",
        inst={k: anv.installning(k) for k in STANDARDINSTALLNINGAR},
        sparade_beslut=sparade,
        valbara_amnen=list(AMNEN),
        partinamn=PARTINAMN,
        **_alternativ(db),
    )


@app.post("/profil")
def spara_profil(
    request: Request,
    sortering: str = Form("nyast"),
    per_sida: int = Form(25),
    amnen: list[str] = Form([]),
    mitt_parti: str = Form(""),
    db: Session = Depends(get_db),
    anv=Depends(kraver_inloggning),
):
    anv.installningar = {
        "sortering": sortering if sortering in SORTERINGAR else "nyast",
        "per_sida": per_sida if per_sida in PER_SIDA_VAL else 25,
        "amnen": [a for a in dict.fromkeys(amnen) if a in AMNEN],
        "mitt_parti": mitt_parti if mitt_parti in PARTIER else "",
    }
    db.commit()
    flash(request, "Inställningarna är sparade.")
    return RedirectResponse("/profil", status_code=303)


@app.post("/profil/radera")
def radera_konto(request: Request, db: Session = Depends(get_db), anv=Depends(kraver_inloggning)):
    db.execute(delete(SparatBeslut).where(SparatBeslut.anvandare_id == anv.id))
    db.delete(anv)
    db.commit()
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# --- JSON-API ----------------------------------------------------------------

def _beslut_json(b: Beslut) -> dict:
    return {
        "id": b.id,
        "kalla": b.kalla,
        "extern_id": b.extern_id,
        "typ": b.typ,
        "beteckning": b.beteckning,
        "titel": b.titel,
        "period": b.period,
        "ansvarig": b.ansvarig,
        "amne": amne_for(b.ansvarig),
        "beslutsdatum": b.beslutsdatum.isoformat() if b.beslutsdatum else None,
        "planerat_beslut": b.planerat_beslut.isoformat() if b.planerat_beslut else None,
        "url": b.url,
    }


@app.get("/api/beslut")
def api_lista(request: Request, db: Session = Depends(get_db)):
    sok = _sok(db, request, None)
    return {
        "totalt": sok["totalt"],
        "sida": sok["sida"],
        "sidor": sok["sidor"],
        "sortering": sok["sortering"],
        "beslut": [_beslut_json(b) for b in sok["rader"]],
    }


@app.get("/api/beslut/{beslut_id}")
def api_detalj(beslut_id: int, db: Session = Depends(get_db)):
    b = db.get(Beslut, beslut_id)
    if b is None:
        raise HTTPException(404)
    vids = [v.id for p in b.punkter for v in p.voteringar]
    partier = _partisammanstallning(db, vids)
    return {
        **_beslut_json(b),
        "sammanfattning": b.sammanfattning,
        "punkter": [
            {
                "nummer": p.nummer,
                "rubrik": p.rubrik,
                "forslag": p.forslag,
                "beslutstyp": p.beslutstyp,
                "utfall": p.utfall,
                "reservationer": p.reservationer,
                "voteringar": [
                    {
                        "avser": v.avser,
                        "ja": v.ja,
                        "nej": v.nej,
                        "avstar": v.avstar,
                        "franvarande": v.franvarande,
                        "partier": partier.get(v.id, []),
                    }
                    for v in p.voteringar
                ],
            }
            for p in b.punkter
        ],
    }
