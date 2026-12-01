"""Statistik över hur partierna röstar.

Ett partis *position* i en votering är det som flest av partiets närvarande
ledamöter röstade (Ja, Nej eller Avstår). Frånvarande räknas inte.
"Ja" betyder i Riksdagen normalt bifall till utskottets förslag.
"""
from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .amnen import AMNEN, amne_for, utskott_for
from .models import Beslut, Beslutspunkt, Rost, Votering

PARTIER = ["S", "SD", "M", "V", "C", "KD", "MP", "L"]
OVANTAT_PCT = 30  # partipar som röstar lika i mindre än så här stor andel räknas som oväntade
# (i praktiken par från olika block – inom blocken ligger samstämmigheten över 40 %)
POSITIONER = ["Ja", "Nej", "Avstår"]


@dataclass
class VoteringInfo:
    id: int
    punkt_id: int
    beslut_id: int
    titel: str
    beteckning: str | None
    rubrik: str | None
    datum: object
    amne: str | None
    ja: int
    nej: int
    avstar: int
    franvarande: int
    partier: dict[str, dict[str, int]] = field(default_factory=dict)  # parti -> {rost: antal}
    _pos: dict = field(default_factory=dict, repr=False)

    @property
    def vinnare(self) -> str:
        return "Ja" if self.ja >= self.nej else "Nej"

    def position(self, parti: str) -> str | None:
        if parti not in self._pos:
            r = self.partier.get(parti) or {}
            narvarande = {k: r.get(k, 0) for k in POSITIONER}
            self._pos[parti] = max(narvarande, key=narvarande.get) if any(narvarande.values()) else None
        return self._pos[parti]


def _hamta(db: Session, period: str | None, amne: str | None) -> list[VoteringInfo]:
    villkor = [Beslut.beslutsdatum.is_not(None)]
    if period:
        villkor.append(Beslut.period == period)
    if amne:
        villkor.append(Beslut.ansvarig.in_(utskott_for([amne])))

    rader = db.execute(
        select(Votering, Beslutspunkt.rubrik, Beslut.id, Beslut.titel, Beslut.beteckning,
               Beslut.beslutsdatum, Beslut.ansvarig)
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .join(Beslut, Beslut.id == Beslutspunkt.beslut_id)
        .where(*villkor)
    ).all()
    vot = {
        v.id: VoteringInfo(
            id=v.id, punkt_id=v.punkt_id, beslut_id=bid, titel=titel, beteckning=bet, rubrik=rubrik, datum=datum,
            amne=amne_for(ansvarig), ja=v.ja, nej=v.nej, avstar=v.avstar, franvarande=v.franvarande,
        )
        for v, rubrik, bid, titel, bet, datum, ansvarig in rader
    }
    if not vot:
        return []

    roster = db.execute(
        select(Rost.votering_id, Rost.parti, Rost.rost, func.count())
        .join(Votering, Votering.id == Rost.votering_id)
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .join(Beslut, Beslut.id == Beslutspunkt.beslut_id)
        .where(*villkor)
        .group_by(Rost.votering_id, Rost.parti, Rost.rost)
    ).all()
    for vid, parti, rost, antal in roster:
        if vid in vot and parti:
            vot[vid].partier.setdefault(parti, {})[rost] = antal
    return list(vot.values())


def _andel(del_: int, helhet: int) -> float | None:
    return round(100 * del_ / helhet, 1) if helhet else None


def berakna(db: Session, period: str | None = None, amne: str | None = None) -> dict:
    voteringar = _hamta(db, period, amne)

    # --- Översikt
    beslut_villkor = [Beslut.beslutsdatum.is_not(None)]
    if period:
        beslut_villkor.append(Beslut.period == period)
    if amne:
        beslut_villkor.append(Beslut.ansvarig.in_(utskott_for([amne])))
    antal_beslut = db.scalar(select(func.count(Beslut.id)).where(*beslut_villkor)) or 0
    antal_punkter = db.scalar(
        select(func.count(Beslutspunkt.id)).join(Beslut, Beslut.id == Beslutspunkt.beslut_id).where(*beslut_villkor)
    ) or 0
    punkter_med_votering = len({v.punkt_id for v in voteringar})

    # --- Per parti
    per_parti = []
    for p in PARTIER:
        pos = Counter(v.position(p) for v in voteringar)
        pos.pop(None, None)
        summa = sum(pos.values())
        vinnande = sum(1 for v in voteringar if v.position(p) == v.vinnare)
        ledamotsroster = Counter()
        avvikare = 0
        for v in voteringar:
            r = v.partier.get(p, {})
            ledamotsroster.update(r)
            egen = v.position(p)
            if egen:
                avvikare += sum(r.get(k, 0) for k in POSITIONER if k != egen)
        narvarande = sum(ledamotsroster[k] for k in POSITIONER)
        alla = narvarande + ledamotsroster["Frånvarande"]
        per_parti.append({
            "parti": p,
            "antal": summa,
            "ja": pos["Ja"], "nej": pos["Nej"], "avstar": pos["Avstår"],
            "ja_pct": _andel(pos["Ja"], summa),
            "nej_pct": _andel(pos["Nej"], summa),
            "avstar_pct": _andel(pos["Avstår"], summa),
            "vinnande_pct": _andel(vinnande, summa),
            "franvaro_pct": _andel(ledamotsroster["Frånvarande"], alla),
            "avvikelse_pct": _andel(avvikare, narvarande),
            "avvikare": avvikare,
        })

    # --- Samstämmighet: hur ofta två partier har samma position
    samstammighet = {}
    for a in PARTIER:
        for b in PARTIER:
            par = [(v.position(a), v.position(b)) for v in voteringar]
            par = [(x, y) for x, y in par if x and y]
            samstammighet[(a, b)] = _andel(sum(1 for x, y in par if x == y), len(par))

    # --- Per ämne: andel ja per parti
    per_amne_vot: dict[str, list[VoteringInfo]] = defaultdict(list)
    for v in voteringar:
        if v.amne:
            per_amne_vot[v.amne].append(v)
    per_amne = []
    for a in AMNEN:
        vs = per_amne_vot.get(a, [])
        if len(vs) < 3:
            continue
        rad = {"amne": a, "antal": len(vs), "partier": {}}
        for p in PARTIER:
            pos = [v.position(p) for v in vs]
            pos = [x for x in pos if x]
            rad["partier"][p] = _andel(sum(1 for x in pos if x == "Ja"), len(pos))
        per_amne.append(rad)

    # --- Sticker ut
    def kort(v: VoteringInfo, **extra) -> dict:
        return {"beslut_id": v.beslut_id, "titel": v.titel, "beteckning": v.beteckning,
                "rubrik": v.rubrik, "datum": v.datum, "ja": v.ja, "nej": v.nej, **extra}

    jamnaste = [kort(v, marginal=abs(v.ja - v.nej))
                for v in sorted(voteringar, key=lambda v: (abs(v.ja - v.nej), -(v.ja + v.nej)))[:8]]

    ensam = []
    ensam_per_parti = Counter()
    for v in voteringar:
        pos = {p: v.position(p) for p in PARTIER}
        pos = {p: x for p, x in pos.items() if x}
        if len(pos) < len(PARTIER) - 1:
            continue
        for p, x in pos.items():
            ovriga = {y for q, y in pos.items() if q != p}
            if len(ovriga) == 1 and x not in ovriga:
                ensam_per_parti[p] += 1
                ensam.append(kort(v, parti=p, rost=x))
    ensam.sort(key=lambda e: (e["datum"] is None, e["datum"]), reverse=True)

    splittrade = []
    for v in voteringar:
        for p in PARTIER:
            egen = v.position(p)
            if not egen:
                continue
            r = v.partier.get(p, {})
            avvik = sum(r.get(k, 0) for k in POSITIONER if k != egen)
            if avvik:
                splittrade.append(kort(v, parti=p, avvikare=avvik, position=egen))
    # Ett beslut kan ha flera voteringar – visa det bara en gång per parti.
    splittrade.sort(key=lambda s: -s["avvikare"])
    sedda = set()
    splittrade = [s for s in splittrade if (k := (s["beslut_id"], s["parti"])) not in sedda and not sedda.add(k)]

    # --- Majoriteter: vilka partier stod på den vinnande sidan?
    majoriteter = Counter()
    for v in voteringar:
        pos = {p: v.position(p) for p in PARTIER if v.position(p)}
        vinnare = tuple(p for p in PARTIER if pos.get(p) == v.vinnare)
        if vinnare:
            majoriteter["Alla partier" if len(vinnare) == len(pos) else ", ".join(vinnare)] += 1
    majoritetslista = [{"partier": k, "antal": n, "pct": _andel(n, len(voteringar))}
                       for k, n in majoriteter.most_common(10)]

    # --- Oväntade allianser: två partier som sällan röstar lika, men gjorde det här
    # i en grupp på högst fem partier mot minst två andra. Gränsen är datadriven:
    # par under OVANTAT_PCT % samstämmighet i urvalet.
    ovantade = []
    for v in voteringar:
        pos = {p: v.position(p) for p in PARTIER if v.position(p)}
        if len(set(pos.values())) < 2:
            continue
        basta = None
        for i, a in enumerate(PARTIER):
            for b in PARTIER[i + 1:]:
                if a in pos and b in pos and pos[a] == pos[b]:
                    s = samstammighet.get((a, b))
                    sida = [p for p in PARTIER if pos.get(p) == pos[a]]
                    motsida = len(pos) - len(sida)
                    if (s is not None and s < OVANTAT_PCT and len(sida) <= 5 and motsida >= 2
                            and (basta is None or s < basta[0])):
                        basta = (s, a, b, sida)
        if basta:
            s, a, b, sida = basta
            ovantade.append(kort(v, par=f"{a} + {b}", par_pct=s, sida=", ".join(sida),
                                 vann=pos[a] == v.vinnare, rost=pos[a]))
    ovantade.sort(key=lambda o: (o["par_pct"], -(o["datum"].toordinal() if o["datum"] else 0)))
    sedda = set()
    ovantade = [o for o in ovantade if (k := (o["beslut_id"], o["par"])) not in sedda and not sedda.add(k)]

    return {
        "majoriteter": majoritetslista,
        "ovantade": ovantade,
        "antal_beslut": antal_beslut,
        "antal_voteringar": len(voteringar),
        "andel_utan_votering": _andel(antal_punkter - punkter_med_votering, antal_punkter),
        "jamnaste_marginal": jamnaste[0]["marginal"] if jamnaste else None,
        "per_parti": per_parti,
        "samstammighet": samstammighet,
        "per_amne": per_amne,
        "jamnaste": jamnaste,
        "ensam": ensam,
        "ensam_per_parti": [{"parti": p, "antal": ensam_per_parti[p]} for p in PARTIER],
        "splittrade": splittrade,
    }


# --- Tillkännagivanden -----------------------------------------------------------

_MOTIONAR = re.compile(r"\(([A-ZÅÄÖ]{1,3})\)")


def tillkannagivanden(db: Session, period: str | None = None, amne: str | None = None) -> list[dict]:
    """Beslutspunkter där riksdagen gav regeringen ett tillkännagivande (ett uppdrag),
    med partierna bakom motionerna som bifölls."""
    villkor = [Beslut.beslutsdatum.is_not(None), Beslutspunkt.forslag.ilike("%tillkännager%")]
    if period:
        villkor.append(Beslut.period == period)
    if amne:
        villkor.append(Beslut.ansvarig.in_(utskott_for([amne])))
    rader = db.execute(
        select(Beslutspunkt, Beslut).join(Beslut, Beslut.id == Beslutspunkt.beslut_id)
        .where(*villkor).order_by(Beslut.beslutsdatum.desc(), Beslutspunkt.ordning)
    ).all()
    ut = []
    for p, b in rader:
        if (p.utfall or "").lower() not in ("utskottet", "bifall", ""):
            continue  # utskottets förslag föll – då blev det inget tillkännagivande
        bifallna = (p.forslag or "").split("bifaller riksdagen", 1)
        partier = list(dict.fromkeys(_MOTIONAR.findall(bifallna[1]))) if len(bifallna) > 1 else []
        mening = (p.forslag or "").split("\n")[0]
        ut.append({"beslut_id": b.id, "titel": b.titel, "beteckning": b.beteckning, "datum": b.beslutsdatum,
                   "rubrik": p.rubrik, "mening": mening, "partier": partier, "amne": amne_for(b.ansvarig),
                   "omrostning": p.beslutstyp == "röstning"})
    return ut


# Enkel cache: statistiken räknas om när datan ändras eller efter 10 minuter.
_CACHE: dict = {}
_TTL = 600


def statistik(db: Session, period: str | None = None, amne: str | None = None) -> dict:
    version = db.execute(select(func.count(Votering.id), func.max(Votering.id))).one()
    nyckel = (period, amne, tuple(version))
    traff = _CACHE.get(nyckel)
    if traff and time.monotonic() - traff[0] < _TTL:
        return traff[1]
    resultat = berakna(db, period, amne)
    if len(_CACHE) > 50:
        _CACHE.clear()
    _CACHE[nyckel] = (time.monotonic(), resultat)
    return resultat
