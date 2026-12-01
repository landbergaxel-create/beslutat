"""Sökning i all text och markering av träffar.

I PostgreSQL används fulltextsökning med svensk ordlista (`websearch_to_tsquery`),
som klarar böjningar ("förbud" hittar "förbudet"), "exakta fraser" och -uteslutning.
I SQLite (utveckling och tester) görs en enklare sökning med LIKE.
"""
from __future__ import annotations

import html
import re
from collections import OrderedDict
from dataclasses import dataclass, field

from markupsafe import Markup
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from .amnen import utskott_for
from .models import Beslut, Dokument, Textavsnitt

TYPER = OrderedDict([
    ("prop", "Propositioner och skrivelser"),
    ("bet", "Betänkanden"),
    ("debatt", "Debatter i kammaren"),
])
TYPNAMN = {"prop": "Proposition", "skr": "Skrivelse", "bet": "Betänkande", "debatt": "Debatt",
           "mot": "Motion", "rskr": "Riksdagsskrivelse"}


# --- Markering av träffar ----------------------------------------------------

def sokord(q: str) -> list[str]:
    """Ord att markera: utan operatorer, citattecken och uteslutna ord."""
    ord_ = re.findall(r'-?"[^"]+"|-?\S+', q or "")
    ut = []
    for o in ord_:
        if o.startswith("-") or o.lower() in ("or", "eller"):
            continue
        o = o.strip('"*')
        if len(o) >= 2:
            ut.append(o)
    return ut


_ANDELSER = ("arnas", "ernas", "ornas", "arna", "erna", "orna", "ande", "ende", "ens", "ets",
             "ar", "er", "or", "en", "et", "na", "s", "n", "a", "e")


def _stam(ord_: str) -> str:
    """Enkel svensk ordstam, så att "vinstuttagen" markerar "vinstuttag" (som PostgreSQL hittar)."""
    if " " in ord_:
        return ord_
    for andelse in _ANDELSER:
        if ord_.lower().endswith(andelse) and len(ord_) - len(andelse) >= 4:
            return ord_[: -len(andelse)]
    return ord_


def _monster(q: str) -> re.Pattern | None:
    termer = sokord(q)
    if not termer:
        return None
    # Matcha ordets stam + valfri ändelse, så att "förbud" även markerar "förbudet".
    delar = [r"\b" + re.escape(_stam(t)).replace(r"\ ", r"\s+") + r"\w*"
             for t in sorted(termer, key=len, reverse=True)]
    return re.compile("(" + "|".join(delar) + ")", re.IGNORECASE)


def rakna(text_: str, q: str) -> int:
    m = _monster(q)
    return len(m.findall(text_)) if m and text_ else 0


def markera(text_: str, q: str) -> Markup:
    """HTML-säker text med <mark> runt träffarna."""
    ren = html.escape(text_ or "")
    m = _monster(q)
    if not m:
        return Markup(ren)
    # Mönstret körs på den escapade texten; sökorden innehåller sällan & < >.
    return Markup(m.sub(lambda x: f"<mark>{x.group(0)}</mark>", ren))


def utdrag(text_: str, q: str, langd: int = 240) -> Markup:
    """Ett utdrag runt första träffen, med markering."""
    t = re.sub(r"(^|\n\n)### ", r"\1", text_ or "").replace("\n\n", " ")
    m = _monster(q)
    traff = m.search(t) if m else None
    if not traff:
        bit = t[:langd]
        return Markup(html.escape(bit) + (" …" if len(t) > langd else ""))
    start = max(0, traff.start() - langd // 2)
    start = t.rfind(" ", 0, start) + 1 if start > 0 else 0
    bit = t[start:start + langd]
    bit = bit[: bit.rfind(" ")] if len(bit) == langd and " " in bit else bit
    return Markup(("… " if start > 0 else "") + markera(bit, q) + (" …" if start + len(bit) < len(t) else ""))


# --- Sökning -----------------------------------------------------------------

@dataclass
class Traff:
    avsnitt_id: int
    dokument: Dokument
    avsnitt: Textavsnitt
    utdrag: Markup


@dataclass
class Grupp:
    beslut: Beslut
    traffar: list[Traff] = field(default_factory=list)
    i_beslutet: bool = False  # träff i titel/sammanfattning


def _filter(typer: list[str], period: str | None, amne: str | None):
    """(villkor på beslutet, villkor på dokumentet)"""
    beslut_v, dok_v = [], []
    if period:
        beslut_v.append(Beslut.period == period)
    if amne:
        beslut_v.append(Beslut.ansvarig.in_(utskott_for([amne])))
    if typer:
        dok_v.append(Dokument.typ.in_(set(typer) | ({"skr"} if "prop" in typer else set())))
    return beslut_v, dok_v


_VEKTOR = "to_tsvector('swedish', coalesce({t}.rubrik, '') || ' ' || coalesce({t}.text, ''))"
_BESLUT_VEKTOR = "to_tsvector('swedish', coalesce(beslut.titel, '') || ' ' || coalesce(beslut.sammanfattning, ''))"
_FRAGA = "websearch_to_tsquery('swedish', :q)"


def sok(db: Session, q: str, typer: list[str], period: str | None = None, amne: str | None = None,
        sortering: str = "relevans", sida: int = 1, per_sida: int = 15) -> tuple[list[Grupp], int]:
    """Söker i all text. Returnerar (grupper för sidan, totalt antal grupper)."""
    q = (q or "").strip()
    if not q:
        return [], 0
    pg = db.get_bind().dialect.name == "postgresql"
    beslut_v, dok_v = _filter(typer, period, amne)
    bas = (
        select(Textavsnitt.id, Beslut.id)
        .join(Dokument, Dokument.id == Textavsnitt.dokument_id)
        .join(Beslut, Beslut.id == Dokument.beslut_id)
        .where(*beslut_v, *dok_v)
    )
    if pg:
        vektor = _VEKTOR.format(t="textavsnitt")
        traffrader = db.execute(
            bas.where(text(f"{vektor} @@ {_FRAGA}").bindparams(q=q))
            .order_by(text(f"ts_rank({vektor}, {_FRAGA}) DESC").bindparams(q=q))
            .limit(1500)
        ).all()
        beslut_traff = set(db.scalars(
            select(Beslut.id).where(text(f"{_BESLUT_VEKTOR} @@ {_FRAGA}").bindparams(q=q), *beslut_v)
        ))
    else:
        termer = sokord(q) or [q]
        traffrader = db.execute(
            bas.where(*[or_(Textavsnitt.text.ilike(f"%{t}%"), Textavsnitt.rubrik.ilike(f"%{t}%")) for t in termer])
            .order_by(Dokument.ordning, Textavsnitt.ordning)
            .limit(1500)
        ).all()
        beslut_traff = set(db.scalars(
            select(Beslut.id).where(
                *[or_(Beslut.titel.ilike(f"%{t}%"), Beslut.sammanfattning.ilike(f"%{t}%")) for t in termer],
                *beslut_v)
        ))

    # Gruppera per beslut i relevansordning – högst tre träffar per beslut.
    ordning: OrderedDict[int, list[int]] = OrderedDict()
    for aid, bid in traffrader:
        lista = ordning.setdefault(bid, [])
        if len(lista) < 3:
            lista.append(aid)
    for bid in beslut_traff:
        ordning.setdefault(bid, [])

    nycklar = list(ordning)
    if sortering == "nyast" or not pg:
        datum = dict(db.execute(select(Beslut.id, Beslut.beslutsdatum).where(Beslut.id.in_(nycklar))).all())
        nycklar.sort(key=lambda b: (datum.get(b) is not None, datum.get(b)), reverse=True)
    else:
        # Beslut vars titel eller sammanfattning matchar visas först.
        nycklar.sort(key=lambda b: b not in beslut_traff)
    totalt = len(nycklar)
    sidans = nycklar[(sida - 1) * per_sida: sida * per_sida]

    beslut = {b.id: b for b in db.scalars(select(Beslut).where(Beslut.id.in_(sidans)))}
    avsnitt_ids = [a for b in sidans for a in ordning[b]]
    avsnitt = {a.id: a for a in db.scalars(select(Textavsnitt).where(Textavsnitt.id.in_(avsnitt_ids)))}
    dokument = {d.id: d for d in db.scalars(select(Dokument).where(Dokument.id.in_({a.dokument_id for a in avsnitt.values()})))}

    grupper = []
    for bid in sidans:
        g = Grupp(beslut=beslut[bid], i_beslutet=bid in beslut_traff)
        for aid in ordning[bid]:
            a = avsnitt[aid]
            g.traffar.append(Traff(avsnitt_id=aid, dokument=dokument[a.dokument_id], avsnitt=a, utdrag=utdrag(a.text, q)))
        grupper.append(g)
    return grupper, totalt
