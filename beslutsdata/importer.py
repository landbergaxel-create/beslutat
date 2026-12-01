"""Sparar normaliserad data från en källa i databasen.

Importen är idempotent: körs den igen ersätts ett befintligt besluts
punkter och voteringar med den senaste versionen från källan.
"""
from __future__ import annotations

import logging
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from .kallor.base import BeslutData, DokumentData, Kalla, OrganInfo, VoteringData
from .models import Beslut, Beslutspunkt, Dokument, Organ, Person, Rost, Textavsnitt, Votering

log = logging.getLogger(__name__)


def hamta_eller_skapa_organ(s: Session, info: OrganInfo) -> Organ:
    organ = s.scalar(select(Organ).where(Organ.kod == info.kod))
    if organ is None:
        organ = Organ(kod=info.kod, namn=info.namn, typ=info.typ)
        s.add(organ)
        s.flush()
    return organ


class _PersonCache:
    def __init__(self, s: Session, kalla: str):
        self.s, self.kalla = s, kalla
        self.cache: dict[str, Person] = {
            p.extern_id: p
            for p in s.scalars(select(Person).where(Person.kalla == kalla))
        }

    def hamta(self, extern_id: str | None, namn: str, parti: str | None, valkrets):
        if not extern_id:
            return None
        p = self.cache.get(extern_id)
        if p is None:
            p = Person(kalla=self.kalla, extern_id=extern_id, namn=namn)
            self.s.add(p)
            self.cache[extern_id] = p
        # Nya personer får uppgifterna från rösten. Nuvarande parti och valkrets
        # sätts sedan från Riksdagens personlista (berika_personer), eftersom
        # omröstningarna inte importeras i tidsordning.
        p.namn = namn or p.namn
        p.parti = p.parti or parti
        p.valkrets = p.valkrets or valkrets
        return p


def _bygg_votering(v: VoteringData, personer: _PersonCache) -> Votering:
    votering = Votering(extern_id=v.extern_id, avser=v.avser)
    if v.roster:
        rakna = Counter(r.rost for r in v.roster)
        votering.ja = rakna["Ja"]
        votering.nej = rakna["Nej"]
        votering.avstar = rakna["Avstår"]
        votering.franvarande = rakna["Frånvarande"]
        for r in v.roster:
            votering.roster.append(
                Rost(
                    person=personer.hamta(r.person_extern_id, r.namn, r.parti, r.valkrets),
                    parti=r.parti,
                    rost=r.rost,
                )
            )
    else:
        votering.ja = v.ja or 0
        votering.nej = v.nej or 0
        votering.avstar = v.avstar or 0
        votering.franvarande = v.franvarande or 0
    return votering


def spara_beslut(
    s: Session, kalla: str, organ: Organ, data: BeslutData, personer: _PersonCache
) -> Beslut:
    beslut = s.scalar(
        select(Beslut).where(Beslut.kalla == kalla, Beslut.extern_id == data.extern_id)
    )
    if beslut is None:
        beslut = Beslut(kalla=kalla, extern_id=data.extern_id, organ=organ)
        s.add(beslut)

    for falt in (
        "typ", "titel", "beteckning", "sammanfattning", "period",
        "ansvarig", "beslutsdatum", "planerat_beslut", "utfall", "kammarbeslut", "url",
    ):
        setattr(beslut, falt, getattr(data, falt))

    beslut.punkter.clear()
    s.flush()
    for i, p in enumerate(data.punkter):
        punkt = Beslutspunkt(
            ordning=i,
            nummer=p.nummer,
            rubrik=p.rubrik,
            forslag=p.forslag,
            beslutstyp=p.beslutstyp,
            utfall=p.utfall,
            reservationer=p.reservationer,
        )
        for v in p.voteringar:
            punkt.voteringar.append(_bygg_votering(v, personer))
        beslut.punkter.append(punkt)
    _spara_dokument(s, beslut, data.dokument)
    return beslut


def _spara_dokument(s: Session, beslut: Beslut, dokument: list[DokumentData]) -> None:
    """Uppdaterar dokumentlistan. Texten hämtas bara för dokument som saknar den,
    så en stor proposition laddas inte ner på nytt vid varje uppdatering."""
    befintliga = {d.extern_id: d for d in beslut.dokument}
    behall = set()
    for i, dd in enumerate(dokument):
        d = befintliga.get(dd.extern_id)
        if d is None:
            d = Dokument(extern_id=dd.extern_id, text_hamtad=False)
            beslut.dokument.append(d)
        behall.add(dd.extern_id)
        d.ordning = i
        for falt in ("typ", "titel", "beteckning", "undertitel", "datum", "pdf_url", "webb_url"):
            setattr(d, falt, getattr(dd, falt))
        for falt in ("departement", "statsrad"):  # skriv inte över med tomt
            if getattr(dd, falt):
                setattr(d, falt, getattr(dd, falt))
        if not d.text_hamtad and dd.hamta_text is not None:
            try:
                t = dd.hamta_text()
            except Exception:  # noqa: BLE001 – försök igen vid nästa uppdatering
                log.exception("Kunde inte hämta text för %s", dd.extern_id)
                continue
            d.sammanfattning = t.sammanfattning
            d.avsnitt = [
                Textavsnitt(ordning=j, nr=a.nr, rubrik=a.rubrik[:2000], niva=a.niva, sida=a.sida,
                            parti=a.parti, text=a.text)
                for j, a in enumerate(t.avsnitt)
            ]
            d.text_hamtad = True
    for d in list(beslut.dokument):
        if d.extern_id not in behall:
            beslut.dokument.remove(d)


def berika_personer(s: Session, kalla: str, uppgifter: dict[str, dict]) -> int:
    """Fyller i födelseår, kön, bild och status för personer som finns i databasen."""
    antal = 0
    for p in s.scalars(select(Person).where(Person.kalla == kalla)):
        u = uppgifter.get(p.extern_id)
        if u:
            for falt, varde in u.items():
                setattr(p, falt, varde)
            antal += 1
    s.commit()
    return antal


def kor_import(s: Session, kalla: Kalla, **alternativ) -> int:
    """Kör en källa och spara allt. Returnerar antal sparade beslut."""
    organ = hamta_eller_skapa_organ(s, kalla.organ)
    personer = _PersonCache(s, kalla.kod)
    antal = 0
    from .regelfakta import berakna as berakna_fakta

    for data in kalla.hamta(**alternativ):
        beslut = spara_beslut(s, kalla.kod, organ, data, personer)
        s.flush()
        berakna_fakta(s, beslut)
        s.commit()  # committa löpande så att ett avbrott inte förlorar allt
        antal += 1
        log.info("Sparade %s %s", data.beteckning, data.titel)
    return antal
