"""Fakta ur beslutens dokument med fasta regler – utan AI och utan kostnad.

* Ikraftträdande: meningar som "Lagändringarna börjar gälla den 1 juli 2027" ur riksdagens
  sammanfattning, propositionens sammanfattning och avsnittet om ikraftträdande.
* Belopp: meningar med belopp ("cirka 41,1 miljarder kronor per år") ur propositionens
  konsekvensavsnitt, ordagrant.
* Remissinstanserna: deras synpunkter ordagrant, ur stycken med mellanrubriken
  "Remissinstanserna".

Allt återges ordagrant med hänvisning till avsnittet – inget tolkas.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .models import Beslut, Dokument, Regelfakta

VERSION = 2

MANADER = ["januari", "februari", "mars", "april", "maj", "juni", "juli",
           "augusti", "september", "oktober", "november", "december"]
_DATUM = re.compile(r"\b(\d{1,2}) (" + "|".join(MANADER) + r") (\d{4})\b")
_IKRAFTMENING = re.compile(r"(börja[r]? gälla|träd(a|er) i kraft|trätt i kraft|ikraftträdande)", re.I)
_BELOPP = re.compile(
    r"\d[\d\s]*(?:,\d+)?\s?(?:miljoner|miljarder|mnkr|mdkr|tkr|tusen)\s?(?:kronor|kr)?|\d[\d\s]{2,}\s?kronor", re.I
)
_KONSEKVENS = re.compile(r"konsekvens", re.I)
_IKRAFTRUBRIK = re.compile(r"ikraftträdande|övergångsbestämmelser", re.I)
_REMISS = re.compile(r"^### Remissinstansern", re.I)
# Mellanrubriker där andra än regeringen kommer till tals – deras datum är inte beslutets.
_ANDRAS_ROST = re.compile(r"^### (Utredningens|Promemorians|Remissinstansern|Lagrådet|Kommitténs|Betänkandets)", re.I)
_ANDRA_AKTORER = re.compile(r"\b(utredningen|promemorian|remissinstans|kommittén|lagrådet)", re.I)
_MENING = re.compile(r"(?<=[.!?])\s+(?=[A-ZÅÄÖ0-9–•])")


def meningar(text: str) -> list[str]:
    ren = re.sub(r"(^|\n\n)### [^\n]*", " ", text or "").replace("\n", " ")
    ren = re.sub(r"\s{2,}", " ", ren)
    ren = re.sub(r" +([,.;:)])", r"\1", ren)
    return [m.strip() for m in _MENING.split(ren) if m.strip()]


def datum_i(text: str) -> date | None:
    m = _DATUM.search(text)
    if not m:
        return None
    try:
        return date(int(m.group(3)), MANADER.index(m.group(2)) + 1, int(m.group(1)))
    except ValueError:
        return None


def _huvuddokument(beslut: Beslut) -> Dokument | None:
    return next((d for d in beslut.dokument if d.typ in ("prop", "skr") and d.avsnitt), None)


def _regeringens_del(text: str) -> str:
    """Avsnittets text fram till utredningens eller remissinstansernas del."""
    ut = []
    for block in (text or "").split("\n\n"):
        if _ANDRAS_ROST.match(block):
            break
        ut.append(block)
    return "\n\n".join(ut)


def ikraft(beslut: Beslut) -> list[dict]:
    """Meningar om ikraftträdande, i prioritetsordning: riksdagens sammanfattning först."""
    hittade: list[dict] = []
    sedda: set[str] = set()

    def lagg_till(text: str | None, kalla: str, avsnitt: str | None = None):
        for m in meningar(text or ""):
            if _IKRAFTMENING.search(m) and not _ANDRA_AKTORER.search(m) and m not in sedda and len(m) < 400:
                sedda.add(m)
                d = datum_i(m)
                hittade.append({"mening": m, "datum": d.isoformat() if d else "", "kalla": kalla, "avsnitt": avsnitt or ""})

    lagg_till(beslut.sammanfattning, "beslut")
    prop = _huvuddokument(beslut)
    if prop:
        lagg_till(prop.sammanfattning, "prop")
        for a in prop.avsnitt:
            if _IKRAFTRUBRIK.search(a.rubrik):
                lagg_till(_regeringens_del(a.text)[:6000], "prop", a.nr)
    return hittade[:6]


def forsta_ikraft(rader: list[dict]) -> date | None:
    """Datumet då beslutet (huvudsakligen) börjar gälla. Riksdagens egen sammanfattning
    går före propositionen; inom en källa väljs det vanligaste datumet, annars det tidigaste.
    Säger riksdagens sammanfattning att något börjar gälla utan att ange datum ("den dag som
    regeringen bestämmer") finns inget säkert datum."""
    for kalla in ("beslut", "prop"):
        egna = [r for r in rader if r["kalla"] == kalla]
        datum = [date.fromisoformat(r["datum"]) for r in egna if r["datum"]]
        if egna and not datum and kalla == "beslut":
            return None
        if datum:
            vanligast = Counter(datum).most_common()
            return vanligast[0][0] if vanligast[0][1] > 1 else min(datum)
    return None


def belopp(beslut: Beslut, max_antal: int = 8) -> list[dict]:
    prop = _huvuddokument(beslut)
    if not prop:
        return []
    ut, sedda = [], set()
    i_konsekvens = False
    for a in prop.avsnitt:
        if a.niva == 1:
            i_konsekvens = bool(_KONSEKVENS.search(a.rubrik))
        if not (i_konsekvens or _KONSEKVENS.search(a.rubrik)):
            continue
        for m in meningar(a.text):
            if _BELOPP.search(m) and m not in sedda and 20 < len(m) < 500:
                sedda.add(m)
                ut.append({"mening": m, "avsnitt": a.nr or "", "rubrik": a.rubrik})
                if len(ut) >= max_antal:
                    return ut
    return ut


def remiss(beslut: Beslut) -> tuple[list[dict], int]:
    """(utdrag, totalt antal remissavsnitt). Utdragen är det första stycket efter rubriken."""
    prop = _huvuddokument(beslut)
    if not prop:
        return [], 0
    ut, antal = [], 0
    for a in prop.avsnitt:
        block = a.text.split("\n\n")
        for i, b in enumerate(block):
            if _REMISS.match(b):
                stycken = []
                for nasta in block[i + 1:]:
                    if nasta.startswith("### "):
                        break
                    stycken.append(nasta)
                if stycken:
                    antal += 1
                    text = re.sub(r" +([,.;:)])", r"\1", " ".join(stycken))
                    ut.append({"avsnitt": a.nr or "", "rubrik": a.rubrik,
                               "text": text if len(text) <= 700 else text[:700].rsplit(" ", 1)[0] + " …"})
                break
    return ut[:12], antal


def berakna(db: Session, beslut: Beslut) -> Regelfakta:
    rf = db.scalar(select(Regelfakta).where(Regelfakta.beslut_id == beslut.id)) or Regelfakta(beslut_id=beslut.id)
    db.add(rf)
    rader = ikraft(beslut)
    rf.ikraft, rf.forsta_ikraft = rader, forsta_ikraft(rader)
    rf.belopp = belopp(beslut)
    rf.remiss, rf.remiss_antal = remiss(beslut)
    rf.version = VERSION
    return rf


def berakna_saknade(db: Session, max_antal: int = 200, alla: bool = False) -> int:
    """Räknar fram fakta för beslut som saknar dem (eller har en äldre version)."""
    fraga = select(Beslut).options(selectinload(Beslut.dokument).selectinload(Dokument.avsnitt))
    if not alla:
        klara = select(Regelfakta.beslut_id).where(Regelfakta.version >= VERSION)
        fraga = fraga.where(Beslut.id.not_in(klara))
    antal = 0
    for b in db.scalars(fraga.limit(max_antal)).all():
        berakna(db, b)
        antal += 1
    db.commit()
    return antal
