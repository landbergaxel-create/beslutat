"""Statistik per ledamot: närvaro, hur hen röstar och när hen gått emot sitt parti.

Partiets linje i en votering = det som flest av partiets närvarande ledamöter
röstade (samma definition som på statistiksidan).
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .amnen import amne_for
from .models import Beslut, Beslutspunkt, Person, Rost, Votering

POSITIONER = ("Ja", "Nej", "Avstår")
# Partilösa ("-") har ingen gemensam linje och räknas aldrig som avvikande.
PARTIER = {"S", "SD", "M", "V", "C", "KD", "MP", "L"}


def _beslutade():
    return (
        select(Votering.id)
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .join(Beslut, Beslut.id == Beslutspunkt.beslut_id)
        .where(Beslut.beslutsdatum.is_not(None))
    )


def partilinjer(db: Session) -> dict[tuple[int, str], str]:
    """{(votering_id, parti): 'Ja'|'Nej'|'Avstår'}"""
    rader = db.execute(
        select(Rost.votering_id, Rost.parti, Rost.rost, func.count())
        .where(Rost.votering_id.in_(_beslutade()), Rost.rost.in_(POSITIONER))
        .group_by(Rost.votering_id, Rost.parti, Rost.rost)
    ).all()
    raknare: dict[tuple[int, str], Counter] = defaultdict(Counter)
    for vid, parti, rost, antal in rader:
        if parti in PARTIER:
            raknare[(vid, parti)][rost] += antal
    return {k: c.most_common(1)[0][0] for k, c in raknare.items()}


def _andel(del_: int, helhet: int) -> float | None:
    return round(100 * del_ / helhet, 1) if helhet else None


def berakna_alla(db: Session) -> dict[int, dict]:
    """{person_id: {antal, ja, nej, avstar, franvarande, avvikelser, narvaro_pct, med_partiet_pct}}"""
    linjer = partilinjer(db)
    per_person: dict[int, Counter] = defaultdict(Counter)
    avvik: Counter = Counter()
    for pid, vid, parti, rost in db.execute(
        select(Rost.person_id, Rost.votering_id, Rost.parti, Rost.rost)
        .where(Rost.person_id.is_not(None), Rost.votering_id.in_(_beslutade()))
    ):
        per_person[pid][rost] += 1
        linje = linjer.get((vid, parti))
        if rost in POSITIONER and linje and rost != linje:
            avvik[pid] += 1

    resultat = {}
    for pid, c in per_person.items():
        antal = sum(c.values())
        narvarande = sum(c[k] for k in POSITIONER)
        resultat[pid] = {
            "antal": antal,
            "ja": c["Ja"], "nej": c["Nej"], "avstar": c["Avstår"], "franvarande": c["Frånvarande"],
            "avvikelser": avvik[pid],
            "narvaro_pct": _andel(narvarande, antal),
            "med_partiet_pct": _andel(narvarande - avvik[pid], narvarande),
        }
    return resultat


_CACHE: dict = {}
_TTL = 600


def alla(db: Session) -> dict[int, dict]:
    """Cachad version av berakna_alla – räknas om när ny data kommit eller efter 10 min."""
    version = tuple(db.execute(select(func.count(Votering.id), func.max(Votering.id))).one())
    traff = _CACHE.get("alla")
    if traff and traff[0] == version and time.monotonic() - traff[1] < _TTL:
        return traff[2]
    resultat = berakna_alla(db)
    _CACHE["alla"] = (version, time.monotonic(), resultat)
    return resultat


def roster_for(db: Session, person: Person) -> list[dict]:
    """Ledamotens alla röster i fattade beslut, nyast först, med partiets linje."""
    rader = db.execute(
        select(Rost.votering_id, Rost.parti, Rost.rost, Votering.ja, Votering.nej, Votering.avser,
               Beslutspunkt.rubrik, Beslut.id, Beslut.titel, Beslut.beteckning, Beslut.beslutsdatum, Beslut.ansvarig)
        .join(Votering, Votering.id == Rost.votering_id)
        .join(Beslutspunkt, Beslutspunkt.id == Votering.punkt_id)
        .join(Beslut, Beslut.id == Beslutspunkt.beslut_id)
        .where(Rost.person_id == person.id, Beslut.beslutsdatum.is_not(None))
        .order_by(Beslut.beslutsdatum.desc(), Beslut.id.desc(), Beslutspunkt.ordning)
    ).all()
    if not rader:
        return []
    vids = [r[0] for r in rader]
    linjer = {}
    for vid, parti, rost, antal in db.execute(
        select(Rost.votering_id, Rost.parti, Rost.rost, func.count())
        .where(Rost.votering_id.in_(vids), Rost.rost.in_(POSITIONER), Rost.parti.in_(PARTIER))
        .group_by(Rost.votering_id, Rost.parti, Rost.rost)
    ):
        linjer.setdefault((vid, parti), Counter())[rost] += antal
    resultat = []
    for vid, parti, rost, ja, nej, avser, rubrik, bid, titel, bet, datum, ansvarig in rader:
        c = linjer.get((vid, parti))
        linje = c.most_common(1)[0][0] if c else None
        resultat.append({
            "beslut_id": bid, "titel": titel, "beteckning": bet, "datum": datum, "rubrik": rubrik,
            "amne": amne_for(ansvarig), "rost": rost, "parti": parti, "linje": linje,
            "avviker": rost in POSITIONER and linje is not None and rost != linje,
            "ja": ja, "nej": nej, "vann": (rost == "Ja") == (ja >= nej) if rost in ("Ja", "Nej") else None,
        })
    return resultat
