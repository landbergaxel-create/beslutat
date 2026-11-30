"""Databasmodell.

Modellen är källoberoende: Riksdagen, kommuner och regioner lagras i samma
tabeller. Varje rad som kommer från ett API har `kalla` (vilken importmodul)
och `extern_id` (källans eget id) så att importer kan köras om utan dubbletter.

    Organ ──< Beslut ──< Beslutspunkt ──< Votering ──< Rost >── Person
"""
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Organ(Base):
    """Beslutande församling, t.ex. Riksdagen eller Stockholms kommunfullmäktige."""

    __tablename__ = "organ"

    id: Mapped[int] = mapped_column(primary_key=True)
    kod: Mapped[str] = mapped_column(String(100), unique=True)  # "riksdagen", "kommun:0180"
    namn: Mapped[str] = mapped_column(String(200))
    typ: Mapped[str] = mapped_column(String(50))  # riksdag | kommun | region

    beslut: Mapped[list["Beslut"]] = relationship(back_populates="organ")


class Person(Base):
    """Ledamot/förtroendevald."""

    __tablename__ = "person"
    __table_args__ = (UniqueConstraint("kalla", "extern_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kalla: Mapped[str] = mapped_column(String(50))
    extern_id: Mapped[str] = mapped_column(String(100))
    namn: Mapped[str] = mapped_column(String(200))
    parti: Mapped[str | None] = mapped_column(String(20))
    valkrets: Mapped[str | None] = mapped_column(String(200))


class Beslut(Base):
    """Ett ärende som beslutats (eller ska beslutas), t.ex. ett betänkande."""

    __tablename__ = "beslut"
    __table_args__ = (UniqueConstraint("kalla", "extern_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organ_id: Mapped[int] = mapped_column(ForeignKey("organ.id"), index=True)
    kalla: Mapped[str] = mapped_column(String(50))
    extern_id: Mapped[str] = mapped_column(String(100))

    typ: Mapped[str] = mapped_column(String(50))  # betänkande, protokollsparagraf, ...
    beteckning: Mapped[str | None] = mapped_column(String(100))  # "2025/26:UbU30"
    titel: Mapped[str] = mapped_column(Text)
    sammanfattning: Mapped[str | None] = mapped_column(Text)
    period: Mapped[str | None] = mapped_column(String(20), index=True)  # riksmöte / år
    ansvarig: Mapped[str | None] = mapped_column(String(100), index=True)  # utskott/nämnd
    beslutsdatum: Mapped[date | None] = mapped_column(Date, index=True)
    url: Mapped[str | None] = mapped_column(Text)
    uppdaterad: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    organ: Mapped[Organ] = relationship(back_populates="beslut")
    punkter: Mapped[list["Beslutspunkt"]] = relationship(
        back_populates="beslut",
        cascade="all, delete-orphan",
        order_by="Beslutspunkt.ordning",
    )


class Beslutspunkt(Base):
    """En enskild punkt/yrkande inom ett beslut."""

    __tablename__ = "beslutspunkt"

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(
        ForeignKey("beslut.id", ondelete="CASCADE"), index=True
    )
    ordning: Mapped[int] = mapped_column(Integer)
    nummer: Mapped[str | None] = mapped_column(String(20))
    rubrik: Mapped[str | None] = mapped_column(Text)
    forslag: Mapped[str | None] = mapped_column(Text)
    beslutstyp: Mapped[str | None] = mapped_column(String(50))  # acklamation | röstning
    utfall: Mapped[str | None] = mapped_column(String(100))  # vem som vann

    beslut: Mapped[Beslut] = relationship(back_populates="punkter")
    voteringar: Mapped[list["Votering"]] = relationship(
        back_populates="punkt", cascade="all, delete-orphan"
    )


class Votering(Base):
    __tablename__ = "votering"

    id: Mapped[int] = mapped_column(primary_key=True)
    punkt_id: Mapped[int] = mapped_column(
        ForeignKey("beslutspunkt.id", ondelete="CASCADE"), index=True
    )
    extern_id: Mapped[str | None] = mapped_column(String(100), index=True)
    avser: Mapped[str | None] = mapped_column(String(100))  # sakfrågan | motiveringen
    ja: Mapped[int] = mapped_column(Integer, default=0)
    nej: Mapped[int] = mapped_column(Integer, default=0)
    avstar: Mapped[int] = mapped_column(Integer, default=0)
    franvarande: Mapped[int] = mapped_column(Integer, default=0)

    punkt: Mapped[Beslutspunkt] = relationship(back_populates="voteringar")
    roster: Mapped[list["Rost"]] = relationship(
        back_populates="votering", cascade="all, delete-orphan"
    )


class Rost(Base):
    __tablename__ = "rost"

    id: Mapped[int] = mapped_column(primary_key=True)
    votering_id: Mapped[int] = mapped_column(
        ForeignKey("votering.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[int | None] = mapped_column(ForeignKey("person.id"), index=True)
    parti: Mapped[str | None] = mapped_column(String(20), index=True)  # parti vid röstningen
    rost: Mapped[str] = mapped_column(String(20))  # Ja | Nej | Avstår | Frånvarande

    votering: Mapped[Votering] = relationship(back_populates="roster")
    person: Mapped[Person | None] = relationship()


# --- Användare ---------------------------------------------------------------

STANDARDINSTALLNINGAR = {
    "sortering": "nyast",
    "per_sida": 25,
    "amnen": [],  # ämnen (se amnen.py) som förvalt filter
    "mitt_parti": "",  # markeras i röstningar
}


class Anvandare(Base):
    __tablename__ = "anvandare"

    id: Mapped[int] = mapped_column(primary_key=True)
    anvandarnamn: Mapped[str] = mapped_column(String(40), unique=True)
    losenord_hash: Mapped[str] = mapped_column(String(300))
    skapad: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    installningar: Mapped[dict] = mapped_column(JSON, default=dict)

    sparade: Mapped[list["SparatBeslut"]] = relationship(
        back_populates="anvandare", cascade="all, delete-orphan"
    )

    def installning(self, nyckel: str):
        varde = (self.installningar or {}).get(nyckel, STANDARDINSTALLNINGAR[nyckel])
        if nyckel == "amnen" and not isinstance(varde, list):
            return []
        return varde


class SparatBeslut(Base):
    """Beslut som en användare har sparat/följer."""

    __tablename__ = "sparat_beslut"
    __table_args__ = (UniqueConstraint("anvandare_id", "beslut_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    anvandare_id: Mapped[int] = mapped_column(
        ForeignKey("anvandare.id", ondelete="CASCADE"), index=True
    )
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"))
    skapad: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    anvandare: Mapped[Anvandare] = relationship(back_populates="sparade")
    beslut: Mapped[Beslut] = relationship()


# --- Nyheter -----------------------------------------------------------------

class Nyhet(Base):
    """Nyhet eller pressmeddelande från ett RSS-flöde (se nyheter.py)."""

    __tablename__ = "nyhet"
    __table_args__ = (UniqueConstraint("kalla", "extern_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kalla: Mapped[str] = mapped_column(String(50))  # flödets kod
    extern_id: Mapped[str] = mapped_column(String(500))
    avsandare: Mapped[str] = mapped_column(String(100))  # "Regeringen", "Centerpartiet"
    kategori: Mapped[str] = mapped_column(String(20), index=True)  # riksdagen | regeringen | parti
    typ: Mapped[str] = mapped_column(String(50))  # Nyhet | Pressmeddelande
    titel: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    sammanfattning: Mapped[str | None] = mapped_column(Text)
    publicerad: Mapped[datetime | None] = mapped_column(DateTime, index=True)
