"""AI-förädling av beslut: teman och fakta ur propositioner och betänkanden.

För varje beslut skickas ett *urval* av dokumenttexten till Claude (sammanfattning,
ikraftträdande, konsekvenser och remissinstansernas synpunkter – inte hela
propositionen) och svaret kommer tillbaka som JSON enligt SCHEMA:

* teman            – 2–4 finkorniga teman ("Friskolor", "Vinster i välfärden")
* ikrafttradande   – när ändringarna börjar gälla
* ekonomi          – ekonomiska konsekvenser och belopp
* remiss           – remissinstanser för respektive emot
* berorda          – grupper som berörs

Varje uppgift anger vilket avsnitt den kommer från, så att sajten kan länka till källan.
Kräver miljövariabeln ANTHROPIC_API_KEY. Modell: ANALYS_MODELL (standard claude-opus-5-5).
"""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .models import Analys, Beslut, BeslutTema, Dokument, Tema

log = logging.getLogger(__name__)

VERSION = 1  # höj för att analysera om alla beslut med en ny prompt
MODELL = os.environ.get("ANALYS_MODELL", "claude-opus-5-5")
MAX_UNDERLAG = 120_000  # tecken som skickas per beslut (ungefär 30 000 tokens)

SYSTEM = """Du läser utdrag ur riksdagsdokument – regeringens proposition eller skrivelse och \
utskottets betänkande – och plockar ut fakta till en sajt som förklarar riksdagens beslut för \
allmänheten.

Regler:
- Ta bara med uppgifter som står i utdragen. Gissa aldrig och fyll inte i från egen kunskap.
- Var saklig och politiskt neutral. Återge vad dokumenten säger, inte om det är bra eller dåligt.
- Om en uppgift inte framgår: lämna strängen tom eller listan tom.
- Varje utdrag börjar med en hakparentes, t.ex. [Proposition 2025/26:292 – avsnitt 11.2 Ekonomiska konsekvenser]. \
Ange i fältet "avsnitt" numret därifrån ("11.2"). Saknas nummer, ange rubriken.

Fälten:
- teman: 2–4 korta teman (1–4 ord, svenska, stor första bokstav) som beskriver vad beslutet \
handlar om, mer specifikt än politikområdet – t.ex. "Friskolor", "Vinster i välfärden", \
"Ungdomsbrottslighet". Använd ett befintligt tema ordagrant när det passar.
- ikrafttradande: när ändringarna börjar gälla. "datum" som ÅÅÅÅ-MM-DD när ett exakt datum anges, \
annars tom sträng. "beskrivning" en kort mening, t.ex. "De flesta ändringarna börjar gälla den 1 juli 2027."
- ekonomi: "sammanfattning" i en–två meningar om de ekonomiska konsekvenserna för staten, \
kommuner, företag eller enskilda. "poster" med konkreta belopp ordagrant som de anges \
(t.ex. "ca 70 miljoner kronor per år") och vad beloppet avser.
- remiss: namn på remissinstanser (myndigheter, organisationer, kommuner) som uttryckligen \
tillstyrker eller är positiva till huvudförslagen ("for"), respektive avstyrker eller är kritiska \
("emot"). "kommentar": en mening om helhetsbilden, t.ex. "De flesta remissinstanser tillstyrker, \
men flera kommuner är kritiska till ...".
- berorda: grupper som direkt berörs, t.ex. "Enskilda huvudmän för fristående skolor"."""

_TEXT = {"type": "string"}
_AVSNITT = {"type": "string", "description": "Avsnittsnummer (t.ex. 11.2) som uppgiften kommer från"}
SCHEMA = {
    "type": "object",
    "properties": {
        "teman": {"type": "array", "items": _TEXT},
        "ikrafttradande": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"datum": _TEXT, "beskrivning": _TEXT, "avsnitt": _AVSNITT},
                "required": ["datum", "beskrivning", "avsnitt"],
                "additionalProperties": False,
            },
        },
        "ekonomi": {
            "type": "object",
            "properties": {
                "sammanfattning": _TEXT,
                "avsnitt": _AVSNITT,
                "poster": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"belopp": _TEXT, "avser": _TEXT, "avsnitt": _AVSNITT},
                        "required": ["belopp", "avser", "avsnitt"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["sammanfattning", "avsnitt", "poster"],
            "additionalProperties": False,
        },
        "remiss": {
            "type": "object",
            "properties": {
                "for": {"type": "array", "items": _TEXT},
                "emot": {"type": "array", "items": _TEXT},
                "kommentar": _TEXT,
                "avsnitt": _AVSNITT,
            },
            "required": ["for", "emot", "kommentar", "avsnitt"],
            "additionalProperties": False,
        },
        "berorda": {"type": "array", "items": _TEXT},
    },
    "required": ["teman", "ikrafttradande", "ekonomi", "remiss", "berorda"],
    "additionalProperties": False,
}

_IKRAFT = re.compile(r"ikraftträdande|övergångsbestämmelser|träda i kraft", re.I)
_KONSEKVENS = re.compile(r"konsekvens", re.I)
_REMISS = re.compile(r"^### (Remissinstanserna|Remissinstanserna och|Remissinstansernas)", re.I)


# --- Underlag ------------------------------------------------------------------

def _etikett(d: Dokument, nr: str | None, rubrik: str) -> str:
    typ = {"prop": "Proposition", "skr": "Skrivelse", "bet": "Betänkande"}.get(d.typ, d.typ)
    return f"[{typ} {d.beteckning or ''} – avsnitt {nr + ' ' if nr else ''}{rubrik}]"


def underlag(beslut: Beslut) -> str:
    """Utdrag ur beslutets dokument att skicka till modellen. Tom sträng om inget finns."""
    delar: list[str] = [f"Beslut: {beslut.titel} ({beslut.beteckning}, {beslut.ansvarig or ''})"]
    if beslut.sammanfattning:
        delar.append(f"[Riksdagens sammanfattning av beslutet]\n{beslut.sammanfattning}")
    har_text = False
    for d in beslut.dokument:
        if d.typ not in ("prop", "skr", "bet") or not d.text_hamtad:
            continue
        if d.sammanfattning:
            har_text = True
            delar.append(f"{_etikett(d, None, 'Sammanfattning')}\n{d.sammanfattning}")
        if d.typ == "bet":
            continue  # betänkandets sammanfattning räcker – detaljerna står i propositionen
        for a in d.avsnitt:
            if _IKRAFT.search(a.rubrik) or _KONSEKVENS.search(a.rubrik):
                har_text = True
                delar.append(f"{_etikett(d, a.nr, a.rubrik)}\n{a.text[:25_000]}")
        # Remissinstansernas synpunkter står under en mellanrubrik i många avsnitt.
        for a in d.avsnitt:
            block = a.text.split("\n\n")
            for i, b in enumerate(block):
                if _REMISS.match(b):
                    stycken = []
                    for nasta in block[i + 1:]:
                        if nasta.startswith("### "):
                            break
                        stycken.append(nasta)
                    if stycken:
                        har_text = True
                        delar.append(f"{_etikett(d, a.nr, a.rubrik + ' – remissinstanserna')}\n" + "\n\n".join(stycken)[:4_000])
    if not har_text:
        return ""
    text = "\n\n".join(delar)
    return text[:MAX_UNDERLAG]


# --- Anrop -----------------------------------------------------------------------

def _klient():
    import anthropic

    return anthropic.Anthropic()


def _fraga_modellen(klient, text: str, befintliga_teman: list[str]):
    meddelande = (
        "Befintliga teman (återanvänd ordagrant när de passar): "
        + (", ".join(befintliga_teman) if befintliga_teman else "inga ännu")
        + "\n\nUtdrag:\n\n" + text
    )
    return klient.beta.messages.create(
        model=MODELL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": meddelande}],
    )


# --- Spara ---------------------------------------------------------------------------

def slug(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:90] or "tema"


def _datum(s: str) -> date | None:
    try:
        return date.fromisoformat(s.strip()[:10])
    except (ValueError, AttributeError):
        return None


def _rensa(data: dict) -> dict:
    """Trimma och ta bort tomma rader, så att mallarna slipper kontrollera allt."""
    data["teman"] = [t.strip()[:60] for t in data.get("teman", []) if t and t.strip()][:4]
    data["ikrafttradande"] = [i for i in data.get("ikrafttradande", []) if i.get("beskrivning") or i.get("datum")]
    for i in data["ikrafttradande"]:
        i["datum"] = i["datum"] if _datum(i.get("datum", "")) else ""
    eko = data.get("ekonomi") or {}
    eko["poster"] = [p for p in eko.get("poster", []) if p.get("belopp")]
    data["ekonomi"] = eko
    rem = data.get("remiss") or {}
    rem["for"] = [x.strip() for x in rem.get("for", []) if x.strip()]
    rem["emot"] = [x.strip() for x in rem.get("emot", []) if x.strip()]
    data["remiss"] = rem
    data["berorda"] = [b.strip() for b in data.get("berorda", []) if b and b.strip()]
    return data


def _satt_teman(db: Session, beslut: Beslut, namn: list[str]) -> None:
    beslut.teman.clear()
    db.flush()
    for n in namn:
        n = n[:1].upper() + n[1:]
        tema = db.scalar(select(Tema).where(func.lower(Tema.namn) == n.lower()))
        if tema is None:
            s, i = slug(n), 2
            while db.scalar(select(Tema.id).where(Tema.slug == s)):
                s, i = f"{slug(n)}-{i}", i + 1
            tema = Tema(namn=n, slug=s)
            db.add(tema)
            db.flush()
        if all(bt.tema_id != tema.id for bt in beslut.teman):
            beslut.teman.append(BeslutTema(tema_id=tema.id))


def analysera(db: Session, beslut: Beslut, klient=None) -> Analys:
    """Analyserar ett beslut och sparar resultatet (status "tom" om underlag saknas)."""
    analys = db.scalar(select(Analys).where(Analys.beslut_id == beslut.id)) or Analys(beslut_id=beslut.id)
    db.add(analys)
    text = underlag(beslut)
    if not text:
        analys.status, analys.version, analys.data = "tom", VERSION, {}
        db.commit()
        return analys
    analys.version, analys.modell, analys.fel = VERSION, MODELL, None
    analys.status = analys.status or "pågår"
    befintliga = list(db.scalars(select(Tema.namn).order_by(Tema.namn)))
    try:
        svar = _fraga_modellen(klient or _klient(), text, befintliga)
    except Exception as e:  # noqa: BLE001 – ett misslyckat beslut ska inte stoppa resten
        log.exception("Analys misslyckades för %s", beslut.beteckning)
        analys.status, analys.fel = "fel", str(e)[:500]
        db.commit()
        return analys
    analys.modell = getattr(svar, "model", MODELL)
    if svar.stop_reason == "refusal":
        analys.status, analys.fel = "vägrad", "Modellen avböjde"
    elif svar.stop_reason == "max_tokens":
        analys.status, analys.fel = "fel", "Svaret blev för långt (max_tokens)"
    else:
        try:
            raw = next(b.text for b in svar.content if b.type == "text")
            data = _rensa(json.loads(raw))
        except (StopIteration, json.JSONDecodeError, AttributeError) as e:
            analys.status, analys.fel = "fel", f"Ogiltigt svar: {e}"
        else:
            analys.status, analys.data = "klar", data
            datum = [d for d in (_datum(i["datum"]) for i in data["ikrafttradande"]) if d]
            analys.forsta_ikraft = min(datum) if datum else None
            _satt_teman(db, beslut, data["teman"])
    db.commit()
    return analys


def att_analysera(db: Session, max_antal: int, beteckningar: list[str] | None = None, om: bool = False):
    """Beslut som har dokumenttext men saknar (aktuell) analys, nyast först."""
    fraga = (
        select(Beslut)
        .where(Beslut.dokument.any(Dokument.text_hamtad.is_(True)))
        .options(selectinload(Beslut.dokument).selectinload(Dokument.avsnitt))
        .order_by(Beslut.beslutsdatum.desc().nulls_first(), Beslut.planerat_beslut.desc().nulls_last())
    )
    if beteckningar:
        fraga = fraga.where(Beslut.beteckning.in_(beteckningar))
    if not om:
        klara = select(Analys.beslut_id).where(Analys.version >= VERSION, Analys.status.in_(("klar", "vägrad", "tom")))
        fraga = fraga.where(Beslut.id.not_in(klara))
    return db.scalars(fraga.limit(max_antal)).all()


def analysera_saknade(db: Session, max_antal: int = 15, beteckningar: list[str] | None = None,
                      om: bool = False, klient=None) -> dict:
    klient = klient or _klient()
    resultat = {"klar": 0, "fel": 0, "vägrad": 0, "tom": 0}
    for b in att_analysera(db, max_antal, beteckningar, om):
        resultat[analysera(db, b, klient).status] += 1
    return resultat
