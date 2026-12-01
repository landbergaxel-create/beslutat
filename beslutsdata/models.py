"""Databasmodell.

Modellen är källoberoende: Riksdagen, kommuner och regioner lagras i samma
tabeller. Varje rad som kommer från ett API har `kalla` (vilken importmodul)
och `extern_id` (källans eget id) så att importer kan köras om utan dubbletter.

    Organ ──< Beslut ──< Beslutspunkt ──< Votering ──< Rost >── Person
"""
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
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
    fodd_ar: Mapped[int | None] = mapped_column(Integer)
    kon: Mapped[str | None] = mapped_column(String(20))
    bild_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(100))  # "Tjänstgörande riksdagsledamot" m.fl.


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
    beslutsdatum: Mapped[date | None] = mapped_column(Date, index=True)  # när beslutet fattades
    planerat_beslut: Mapped[date | None] = mapped_column(Date, index=True)  # planerat datum, om ej fattat
    utfall: Mapped[str | None] = mapped_column(Text)  # "Bifall till propositionen. Avslag på samtliga motionsyrkanden."
    kammarbeslut: Mapped[str | None] = mapped_column(Text)  # "Kammaren biföll utskottets förslag."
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
    dokument: Mapped[list["Dokument"]] = relationship(
        back_populates="beslut",
        cascade="all, delete-orphan",
        order_by="Dokument.ordning",
    )
    teman: Mapped[list["BeslutTema"]] = relationship(cascade="all, delete-orphan")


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
    reservationer: Mapped[str | None] = mapped_column(String(200))  # partier med annat förslag, "S, V"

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



# --- Dokument och fulltext ---------------------------------------------------

class Dokument(Base):
    """Ett dokument som hör till ett beslut: proposition, betänkande, motion, debatt …"""

    __tablename__ = "dokument"
    __table_args__ = (UniqueConstraint("beslut_id", "extern_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"), index=True)
    extern_id: Mapped[str] = mapped_column(String(100))
    ordning: Mapped[int] = mapped_column(Integer, default=0)
    typ: Mapped[str] = mapped_column(String(20), index=True)  # prop | skr | bet | mot | rskr | debatt
    beteckning: Mapped[str | None] = mapped_column(String(50))
    titel: Mapped[str] = mapped_column(Text)
    undertitel: Mapped[str | None] = mapped_column(Text)  # t.ex. motionärer
    datum: Mapped[date | None] = mapped_column(Date)
    pdf_url: Mapped[str | None] = mapped_column(Text)
    webb_url: Mapped[str | None] = mapped_column(Text)
    sammanfattning: Mapped[str | None] = mapped_column(Text)
    text_hamtad: Mapped[bool] = mapped_column(Boolean, default=False)
    departement: Mapped[str | None] = mapped_column(String(100), index=True)  # för propositioner/skrivelser
    statsrad: Mapped[str | None] = mapped_column(String(100))  # ansvarigt statsråd

    beslut: Mapped[Beslut] = relationship(back_populates="dokument")
    avsnitt: Mapped[list["Textavsnitt"]] = relationship(
        back_populates="dokument", cascade="all, delete-orphan", order_by="Textavsnitt.ordning"
    )


class Textavsnitt(Base):
    """Ett avsnitt (kapitel, rubrik eller anförande) ur ett dokuments text. Sökbart."""

    __tablename__ = "textavsnitt"

    id: Mapped[int] = mapped_column(primary_key=True)
    dokument_id: Mapped[int] = mapped_column(ForeignKey("dokument.id", ondelete="CASCADE"), index=True)
    ordning: Mapped[int] = mapped_column(Integer)
    nr: Mapped[str | None] = mapped_column(String(20))
    rubrik: Mapped[str] = mapped_column(Text)
    niva: Mapped[int] = mapped_column(Integer, default=1)
    sida: Mapped[int | None] = mapped_column(Integer)  # sida i PDF:en
    parti: Mapped[str | None] = mapped_column(String(20))  # för anföranden
    text: Mapped[str] = mapped_column(Text, default="")

    dokument: Mapped[Dokument] = relationship(back_populates="avsnitt")


# --- AI-förädling --------------------------------------------------------------

class Tema(Base):
    """Finkornigt tema, t.ex. "Friskolor" eller "Vinster i välfärden" (satt med AI)."""

    __tablename__ = "tema"

    id: Mapped[int] = mapped_column(primary_key=True)
    namn: Mapped[str] = mapped_column(String(80), unique=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)


class BeslutTema(Base):
    __tablename__ = "beslut_tema"
    __table_args__ = (UniqueConstraint("beslut_id", "tema_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"), index=True)
    tema_id: Mapped[int] = mapped_column(ForeignKey("tema.id", ondelete="CASCADE"), index=True)

    tema: Mapped[Tema] = relationship()


class Analys(Base):
    """Fakta som plockats ut ur beslutets dokument med AI. En per beslut."""

    __tablename__ = "analys"

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(20))  # klar | fel | vägrad
    modell: Mapped[str | None] = mapped_column(String(50))
    version: Mapped[int] = mapped_column(Integer, default=1)  # höj för att köra om alla
    skapad: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # se analys.SCHEMA
    forsta_ikraft: Mapped[date | None] = mapped_column(Date, index=True)  # för listan "Börjar gälla"
    fel: Mapped[str | None] = mapped_column(Text)

    beslut: Mapped[Beslut] = relationship()


class Regelfakta(Base):
    """Fakta utvunna med fasta regler (regelfakta.py) – ordagranna utdrag, ingen AI."""

    __tablename__ = "regelfakta"

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"), unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    ikraft: Mapped[list] = mapped_column(JSON, default=list)
    forsta_ikraft: Mapped[date | None] = mapped_column(Date, index=True)
    belopp: Mapped[list] = mapped_column(JSON, default=list)
    remiss: Mapped[list] = mapped_column(JSON, default=list)
    remiss_antal: Mapped[int] = mapped_column(Integer, default=0)
    lagradet: Mapped[dict | None] = mapped_column(JSON)  # {status, text, meningar, avsnitt}
    lagradet_status: Mapped[str | None] = mapped_column(String(30), index=True)
    eu: Mapped[dict | None] = mapped_column(JSON)  # {genomfor, mening, akter: [{namn, antal, url}]}
    eu_genomfor: Mapped[bool | None] = mapped_column(Boolean, index=True)


class Lagandring(Base):
    """En lag som ett beslut inför, ändrar eller upphäver – ur propositionens lagförslag."""

    __tablename__ = "lagandring"

    id: Mapped[int] = mapped_column(primary_key=True)
    beslut_id: Mapped[int] = mapped_column(ForeignKey("beslut.id", ondelete="CASCADE"), index=True)
    nyckel: Mapped[str] = mapped_column(String(300), index=True)  # "1962-700" eller namnets slug
    sfs: Mapped[str | None] = mapped_column(String(20))
    namn: Mapped[str] = mapped_column(String(400))  # "brottsbalken", "utlänningslagen"
    typ: Mapped[str] = mapped_column(String(20))  # ändring | ny | upphävande
    rubrik: Mapped[str] = mapped_column(Text)
    avsnitt: Mapped[str | None] = mapped_column(String(20))

    beslut: Mapped["Beslut"] = relationship()
