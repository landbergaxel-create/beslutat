"""Hämtar nya beslut och nyheter. Används av `python -m beslutsdata uppdatera`
och av webbtjänstens bakgrundsjobb (AUTO_UPPDATERA=1)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta

from sqlalchemy import func, select

from .db import SessionLocal, init_db
from .importer import kor_import
from .kallor import KALLOR
from .models import Beslut
from .nyheter import hamta_alla

log = logging.getLogger(__name__)

# Tom databas: hämta ett års beslut. Annars räcker de senaste 30 dagarna.
FORSTA_GANGEN_DAGAR = 365
VANLIGT_DAGAR = 30


def uppdatera(dagar: int | None = None) -> dict:
    init_db()
    with SessionLocal() as s:
        if dagar is None:
            tom = not s.scalar(select(func.count(Beslut.id)))
            dagar = FORSTA_GANGEN_DAGAR if tom else VANLIGT_DAGAR
        nyheter = hamta_alla(s)  # nyheter först – de går snabbt
        fran = (date.today() - timedelta(days=dagar)).isoformat()
        beslut = kor_import(s, KALLOR["riksdagen"](), fran=fran)
    return {"fran": fran, "beslut": beslut, "nyheter": nyheter}


def starta_bakgrundsjobb(intervall_timmar: float = 6) -> threading.Thread:
    """Kör uppdatera() direkt och sedan med jämna mellanrum, i en egen tråd."""

    def loop():
        while True:
            try:
                r = uppdatera()
                log.warning("Uppdatering klar: %s beslut sedan %s", r["beslut"], r["fran"])
            except Exception:  # noqa: BLE001 – jobbet får aldrig ta ner webbtjänsten
                log.exception("Uppdateringen misslyckades")
            time.sleep(intervall_timmar * 3600)

    t = threading.Thread(target=loop, name="uppdatering", daemon=True)
    t.start()
    return t
