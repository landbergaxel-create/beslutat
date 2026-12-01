"""Gemensamt gränssnitt för datakällor.

En källa (t.ex. Riksdagen, en kommuns protokoll-API) hämtar data från sitt
API och översätter den till dataklasserna nedan. Importen (importer.py)
sparar sedan dataklasserna i databasen - den vet inget om de enskilda API:erna.

För att lägga till en ny källa: skapa en modul i `kallor/`, ärv från `Kalla`,
dekorera klassen med `@registrera` och importera modulen i `kallor/__init__.py`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterator


@dataclass
class RostData:
    person_extern_id: str | None
    namn: str
    parti: str | None
    rost: str  # Ja | Nej | Avstår | Frånvarande
    valkrets: str | None = None


@dataclass
class VoteringData:
    extern_id: str | None
    avser: str | None = None
    roster: list[RostData] = field(default_factory=list)
    # Används om källan bara har totaler (inga enskilda röster).
    ja: int | None = None
    nej: int | None = None
    avstar: int | None = None
    franvarande: int | None = None


@dataclass
class PunktData:
    nummer: str | None
    rubrik: str | None
    forslag: str | None
    beslutstyp: str | None = None
    utfall: str | None = None
    reservationer: str | None = None  # partier med eget förslag, t.ex. "S, V"
    voteringar: list[VoteringData] = field(default_factory=list)


@dataclass
class AvsnittData:
    rubrik: str
    text: str
    nr: str | None = None
    niva: int = 1
    sida: int | None = None
    parti: str | None = None


@dataclass
class TextData:
    sammanfattning: str | None
    avsnitt: list[AvsnittData]


@dataclass
class DokumentData:
    """Ett dokument som hör till beslutet. Texten kan vara stor, så den hämtas
    via `hamta_text` – och bara om den inte redan finns i databasen."""

    extern_id: str
    typ: str  # prop | skr | bet | mot | rskr | debatt
    titel: str
    beteckning: str | None = None
    undertitel: str | None = None
    datum: date | None = None
    pdf_url: str | None = None
    webb_url: str | None = None
    departement: str | None = None
    statsrad: str | None = None
    hamta_text: Callable[[], TextData] | None = None


@dataclass
class BeslutData:
    extern_id: str
    typ: str
    titel: str
    beteckning: str | None = None
    sammanfattning: str | None = None
    period: str | None = None
    ansvarig: str | None = None
    beslutsdatum: date | None = None
    planerat_beslut: date | None = None
    utfall: str | None = None
    kammarbeslut: str | None = None
    url: str | None = None
    punkter: list[PunktData] = field(default_factory=list)
    dokument: list[DokumentData] = field(default_factory=list)


@dataclass
class OrganInfo:
    kod: str
    namn: str
    typ: str


class Kalla(ABC):
    """Basklass för en datakälla."""

    #: Kort unikt namn, används i CLI och i databasens `kalla`-kolumn.
    kod: str
    #: Vilket organ källans beslut tillhör.
    organ: OrganInfo

    @abstractmethod
    def hamta(self, **alternativ) -> Iterator[BeslutData]:
        """Hämta beslut från källan. Alternativen är källspecifika."""


KALLOR: dict[str, type[Kalla]] = {}


def registrera(cls: type[Kalla]) -> type[Kalla]:
    KALLOR[cls.kod] = cls
    return cls
