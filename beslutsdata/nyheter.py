"""Nyheter och pressmeddelanden från RSS-flöden.

Lägg till fler flöden i FLODEN. `kategori` styr flikarna på sajten:
"riksdagen", "regeringen" eller "parti".

Partiernas pressrum har olika adresser och format. Kontrollera att ett flöde
ger giltig RSS (curl -sL <url> | head) innan det läggs till.
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Nyhet
from .text import html_till_text

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Flode:
    kod: str  # unikt id, sparas i databasen
    avsandare: str  # visas på sajten
    kategori: str  # riksdagen | regeringen | parti
    typ: str  # Nyhet | Pressmeddelande
    url: str


FLODEN: list[Flode] = [
    Flode(
        kod="riksdagen-aktuellt",
        avsandare="Riksdagen",
        kategori="riksdagen",
        typ="Nyhet",
        url="https://data.riksdagen.se/dokumentlista/?cmskategori=startsida&avd=aktuellt"
        "&aktuelltnotistomdatum=1&lang=sv&utformat=rss&sort=datum&sortorder=desc",
    ),
    Flode(
        kod="regeringen-press",
        avsandare="Regeringen",
        kategori="regeringen",
        typ="Pressmeddelande",
        # Kategori 1334 = Pressmeddelande på regeringen.se
        url="https://www.regeringen.se/Filter/RssFeed?filterType=Taxonomy"
        "&filterByType=FilterablePageBase&preFilteredCategories=1334"
        "&rootPageReference=0&filteredContentCategories=1334",
    ),
    # Partiernas pressrum, t.ex.:
    # Flode(kod="c-press", avsandare="Centerpartiet", kategori="parti",
    #       typ="Pressmeddelande", url="https://..."),
]

KATEGORIER = {"riksdagen": "Riksdagen", "regeringen": "Regeringen", "parti": "Partier"}

_ATOM = "{http://www.w3.org/2005/Atom}"
# Riksdagens flöde lägger till "&nbsp;2026-11-30 14:20:00" sist i beskrivningen.
_SLUTDATUM = re.compile(r"\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?\s*$")


@dataclass
class Post:
    extern_id: str
    titel: str
    url: str | None
    sammanfattning: str
    publicerad: datetime | None


def _datum(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)  # RSS: "Mon, 30 Nov 2026 14:20:40 +0200"
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))  # Atom
        except ValueError:
            return None
    if d.tzinfo is not None:
        d = d.astimezone(timezone.utc).replace(tzinfo=None)  # lagra som naiv UTC
    return d


def tolka_flode(xml: bytes | str) -> list[Post]:
    """Tolkar RSS 2.0 eller Atom."""
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    rot = ET.fromstring(xml.lstrip(b"\xef\xbb\xbf").strip())
    poster: list[Post] = []

    for item in rot.iter("item"):  # RSS
        lank = (item.findtext("link") or "").strip() or None
        guid = (item.findtext("guid") or "").strip() or lank
        if not guid:
            continue
        text = _SLUTDATUM.sub("", html_till_text(item.findtext("description")))
        poster.append(Post(
            extern_id=guid,
            titel=html_till_text(item.findtext("title")) or "(utan rubrik)",
            url=lank,
            sammanfattning=text,
            publicerad=_datum(item.findtext("pubDate") or item.findtext(f"{_ATOM}updated")),
        ))

    for entry in rot.iter(f"{_ATOM}entry"):  # Atom
        lank_el = entry.find(f"{_ATOM}link")
        lank = lank_el.get("href") if lank_el is not None else None
        guid = (entry.findtext(f"{_ATOM}id") or "").strip() or lank
        if not guid:
            continue
        poster.append(Post(
            extern_id=guid,
            titel=html_till_text(entry.findtext(f"{_ATOM}title")) or "(utan rubrik)",
            url=lank,
            sammanfattning=html_till_text(
                entry.findtext(f"{_ATOM}summary") or entry.findtext(f"{_ATOM}content")
            ),
            publicerad=_datum(entry.findtext(f"{_ATOM}published") or entry.findtext(f"{_ATOM}updated")),
        ))
    return poster


def spara_poster(s: Session, flode: Flode, poster: list[Post]) -> int:
    """Sparar nya poster och uppdaterar befintliga. Returnerar antal nya."""
    befintliga = {
        n.extern_id: n
        for n in s.scalars(select(Nyhet).where(Nyhet.kalla == flode.kod))
    }
    nya = 0
    for p in poster:
        n = befintliga.get(p.extern_id)
        if n is None:
            n = Nyhet(kalla=flode.kod, extern_id=p.extern_id)
            s.add(n)
            befintliga[p.extern_id] = n
            nya += 1
        n.avsandare = flode.avsandare
        n.kategori = flode.kategori
        n.typ = flode.typ
        n.titel = p.titel
        n.url = p.url
        n.sammanfattning = p.sammanfattning or None
        n.publicerad = p.publicerad
    s.commit()
    return nya


def hamta_alla(s: Session, client: httpx.Client | None = None) -> dict[str, int]:
    """Hämtar alla flöden. Ett flöde som inte svarar hoppas över."""
    client = client or httpx.Client(
        timeout=30, follow_redirects=True, headers={"User-Agent": "beslutsdata/0.1"}
    )
    resultat = {}
    for f in FLODEN:
        try:
            r = client.get(f.url)
            r.raise_for_status()
            resultat[f.kod] = spara_poster(s, f, tolka_flode(r.content))
            log.debug("%s: %d nya", f.kod, resultat[f.kod])
        except (httpx.HTTPError, ET.ParseError) as e:
            log.warning("%s: kunde inte hämtas (%s)", f.kod, e)
            resultat[f.kod] = -1
    return resultat
