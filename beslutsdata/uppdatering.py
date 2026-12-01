"""Hämtar nya och ändrade beslut. Används av `python -m beslutsdata uppdatera`
och av webbtjänstens bakgrundsjobb (AUTO_UPPDATERA=1)."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, timedelta

from sqlalchemy import func, or_, select

from .db import SessionLocal, init_db
from .importer import berika_personer, kor_import
from .kallor import KALLOR
from .models import Beslut

log = logging.getLogger(__name__)

# Tom databas: hämta ett års beslut. Annars räcker de senaste 30 dagarna.
FORSTA_GANGEN_DAGAR = 365
VANLIGT_DAGAR = 30
BAKATFYLLNAD_PER_KORNING = 40


def uppdatera(dagar: int | None = None) -> dict:
    init_db()
    with SessionLocal() as s:
        if dagar is None:
            tom = not s.scalar(select(func.count(Beslut.id)))
            dagar = FORSTA_GANGEN_DAGAR if tom else VANLIGT_DAGAR
        fran = (date.today() - timedelta(days=dagar)).isoformat()
        riksdagen = KALLOR["riksdagen"]()

        # 1. Nya betänkanden (och de som ändrats nyligen).
        nya = kor_import(s, riksdagen, fran=fran)

        # 2. Äldre betänkanden som inte beslutats än: datum flyttas och
        #    besluten fattas, så de hämtas om tills de är avgjorda.
        #    (Ett beslutsdatum i framtiden kommer från en äldre version som
        #    sparade planerade datum som beslutsdatum – de rättas också.)
        ej_beslutade = s.scalars(
            select(Beslut.beteckning).where(
                Beslut.kalla == "riksdagen",
                or_(Beslut.beslutsdatum.is_(None), Beslut.beslutsdatum > date.today()),
                Beslut.beteckning.is_not(None),
            )
        ).all()
        omhamtade = kor_import(s, riksdagen, beteckningar=list(ej_beslutade)) if ej_beslutade else 0

        # 3. Beslut som importerades innan dokumenten fanns: hämta dokument och
        #    text successivt (ett begränsat antal per körning för att sprida lasten).
        utan_dokument = s.scalars(
            select(Beslut.beteckning)
            .where(Beslut.kalla == "riksdagen", Beslut.beteckning.is_not(None), ~Beslut.dokument.any())
            .order_by(Beslut.beslutsdatum.desc().nulls_last())
            .limit(BAKATFYLLNAD_PER_KORNING)
        ).all()
        if utan_dokument:
            kor_import(s, riksdagen, beteckningar=list(utan_dokument))

        # 3b. Beslut som saknar utfall/departement (importerade före den funktionen):
        #     hämta om dem successivt. Texterna laddas inte ner igen.
        utan_metadata = s.scalars(
            select(Beslut.beteckning)
            .where(Beslut.kalla == "riksdagen", Beslut.beslutsdatum.is_not(None), Beslut.utfall.is_(None),
                   Beslut.beteckning.is_not(None), Beslut.beteckning.not_in(list(utan_dokument)))
            .order_by(Beslut.beslutsdatum.desc())
            .limit(BAKATFYLLNAD_PER_KORNING)
        ).all()
        if utan_metadata:
            kor_import(s, riksdagen, beteckningar=list(utan_metadata))

        # 3c. Regelbaserade fakta för beslut som saknar dem (lokalt, inga anrop).
        from .regelfakta import berakna_saknade as berakna_fakta

        berakna_fakta(s, 500)

        # 4. AI-förädling (teman och fakta) – bara om en API-nyckel finns.
        analyserade = {}
        if os.environ.get("ANTHROPIC_API_KEY"):
            from .analys import analysera_saknade

            try:
                analyserade = analysera_saknade(s, int(os.environ.get("ANALYS_PER_KORNING", "15")))
            except Exception:  # noqa: BLE001
                log.exception("AI-analysen misslyckades")

        # 5. Bilder, födelseår och status för ledamöterna.
        try:
            personer = berika_personer(s, "riksdagen", riksdagen.hamta_personer())
        except Exception:  # noqa: BLE001 – personuppgifterna är inte kritiska
            log.exception("Kunde inte hämta ledamotsuppgifter")
            personer = 0
    return {"fran": fran, "beslut": nya, "omhamtade": omhamtade, "personer": personer, "analyserade": analyserade,
            "bakatfyllda": len(utan_dokument)}


def starta_bakgrundsjobb(intervall_timmar: float = 6) -> threading.Thread:
    """Kör uppdatera() direkt och sedan med jämna mellanrum, i en egen tråd."""

    def loop():
        while True:
            try:
                r = uppdatera()
                log.warning("Uppdatering klar: %s beslut sedan %s, %s ej beslutade omhämtade",
                            r["beslut"], r["fran"], r["omhamtade"])
            except Exception:  # noqa: BLE001 – jobbet får aldrig ta ner webbtjänsten
                log.exception("Uppdateringen misslyckades")
            time.sleep(intervall_timmar * 3600)

    t = threading.Thread(target=loop, name="uppdatering", daemon=True)
    t.start()
    return t
