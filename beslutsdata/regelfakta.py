"""Fakta ur beslutens dokument med fasta regler – utan AI och utan kostnad.

* Ikraftträdande: meningar som "Lagändringarna börjar gälla den 1 juli 2027" ur riksdagens
  sammanfattning, propositionens sammanfattning och avsnittet om ikraftträdande.
* Belopp: meningar med belopp ("cirka 41,1 miljarder kronor per år") ur propositionens
  konsekvensavsnitt, ordagrant.
* Remissinstanserna: deras synpunkter ordagrant, ur stycken med mellanrubriken
  "Remissinstanserna".

* Lagar: vilka lagar propositionen inför, ändrar eller upphäver (lagförslagens rubriker).
* Lagrådet: vad Lagrådet tyckte och om regeringen följde det, ur avsnittet "Lagrådet".
* EU-rätt: om propositionen genomför EU-rätt (enligt dess egen sammanfattning) och vilka
  EU-rättsakter den hänvisar till, med länk till EUR-Lex.

Allt återges ordagrant med hänvisning till avsnittet – inget tolkas.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .models import Beslut, Dokument, Lagandring, Regelfakta

VERSION = 3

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
_MENING = re.compile(
    r"(?<=[.!?])(?<!kap\.)(?<!prop\.)(?<!bet\.)(?<!dir\.)(?<!nr\.)(?<! s\.)(?<!jfr\.)(?<!bl\.a\.)(?<!t\.ex\.)\s+(?=[A-ZÅÄÖ0-9–•])"
)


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


# --- Lagar -------------------------------------------------------------------------

# Balkar och grundlagar anges utan SFS-nummer i lagförslagens rubriker.
BALKAR = {
    "brottsbalken": "1962:700", "rättegångsbalken": "1942:740", "miljöbalken": "1998:808",
    "socialförsäkringsbalken": "2010:110", "föräldrabalken": "1949:381", "äktenskapsbalken": "1987:230",
    "ärvdabalken": "1958:637", "jordabalken": "1970:994", "utsökningsbalken": "1981:774",
    "regeringsformen": "1974:152", "riksdagsordningen": "2014:801", "tryckfrihetsförordningen": "1949:105",
    "yttrandefrihetsgrundlagen": "1991:1469", "successionsordningen": "1810:0926",
}
_LAGRUBRIK = re.compile(r"^(?:\d+(?:\.\d+)*\s+)?Förslag(?:et)? till ((?:lag\b|[a-zåäö-]+lag\b|[a-zåäö-]+balk|[a-zåäö-]+förordning).*)$")
_SFS = re.compile(r"\((\d{4}:\d+)\)")
_RIKSDAGSBESLUT_LAG = re.compile(r"förslag till\s+(?:\d+\.\s*)?((?:lag\b|[a-zåäö-]+lag\b)[^.;\n]*?(?:\(\d{4}:\d+\))?)\s*[.,;\n]", re.I)


def _slug(text: str) -> str:
    t = text.lower().translate(str.maketrans("åäöé", "aaoe"))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:200]


def tolka_lag(titel: str) -> dict | None:
    """"lag om ändring i utlänningslagen (2005:716)" -> {namn, sfs, typ, nyckel}."""
    titel = re.sub(r"\s+", " ", titel).strip().rstrip(".,;")
    typ = "ny"
    mal = titel
    if m := re.match(r"lag om ändring i (.+)$", titel):
        typ, mal = "ändring", m.group(1)
    elif m := re.match(r"lag om upphävande av (.+)$", titel):
        typ, mal = "upphävande", m.group(1)
    # "lagen (2025:1415) om ändring i brottsbalken" – en ändringslag; räkna den till brottsbalken.
    if m := re.match(r"lagen \(\d{4}:\d+\) om ändring i (.+)$", mal):
        mal = m.group(1)
    sfs = _SFS.search(mal)
    namn = _SFS.sub("", mal).replace("  ", " ").strip()
    if typ == "ny":
        namn = mal
    if not namn or len(namn) > 300:
        return None
    sfs_nr = sfs.group(1) if sfs else BALKAR.get(namn.lower())
    if sfs_nr and re.fullmatch(r"\d{4}:0+", sfs_nr):
        sfs_nr = None  # "(2026:000)": lagen har inte fått något nummer ännu
    if typ == "ny" and not sfs:
        sfs_nr = None
    nyckel = sfs_nr.replace(":", "-") if sfs_nr else _slug(namn)
    return {"namn": namn, "sfs": sfs_nr, "typ": typ, "nyckel": nyckel, "rubrik": titel}


def lagar(beslut: Beslut) -> list[dict]:
    prop = _huvuddokument(beslut)
    if not prop or prop.typ != "prop":
        return []
    ut: dict[str, dict] = {}

    def lagg_till(titel: str, avsnitt: str | None):
        lag = tolka_lag(titel)
        if lag and lag["nyckel"] not in ut:
            ut[lag["nyckel"]] = {**lag, "avsnitt": avsnitt or ""}

    for a in prop.avsnitt:
        if m := _LAGRUBRIK.match(a.rubrik or ""):
            lagg_till(m.group(1), a.nr)
    if not ut:
        # Dokument som inte gick att dela i avsnitt: rubrikerna i kapitlet Lagtext.
        text = "\n".join(a.text for a in prop.avsnitt)
        kap = re.search(r"\n(\d+) Lagtext\n", text)
        if kap:
            for m in re.finditer(rf"\n{kap.group(1)}\.\d+ Förslag till ([^\n]+)", text):
                lagg_till(m.group(1), None)
        if not ut:
            for m in _RIKSDAGSBESLUT_LAG.finditer(text[:20000]):
                lagg_till(m.group(1), None)
    return list(ut.values())


# --- Lagrådet ------------------------------------------------------------------------

LAGRADET_STATUS = {
    "kritiskt": "Lagrådet var kritiskt",
    "utan_erinran": "Inga invändningar",
    "foljer": "Regeringen följer Lagrådet",
    "foljer_i_huvudsak": "Regeringen följer i huvudsak Lagrådet",
    "foljer_delvis": "Regeringen följer delvis Lagrådet",
    "foljer_inte": "Regeringen följer inte Lagrådet",
    "synpunkter": "Lagrådet hade synpunkter",
    "inte_hort": "Lagrådet tillfrågades inte",
}
_LR_RUBRIK = re.compile(r"^### Lagrådet", re.I)
_LR_RUTIN = re.compile(r"beslutade den .* (inhämta|hämta in) Lagrådets yttrande|Lagrådets yttrande finns i bilaga|^Lagrådsremissens", re.I)
_LR_KRITISK = re.compile(r"avstyrker|inte bör läggas till grund|inte uppfyller beredningskravet|kan inte tillstyrka|allvarliga invändningar|bör inte genomföras", re.I)
_LR_INTE_HORT = re.compile(r"Lagrådets hörande skulle sakna betydelse|inte (inhämtat|hämtat in) Lagrådets yttrande", re.I)
_LR_POSITIV = re.compile(r"utan erinran|inga invändningar|inte någon erinran|ställer sig positiv|tillstyrker", re.I)
_LR_FOLJER = re.compile(r"följer (inte |delvis |i huvudsak |)Lagrådets", re.I)


def lagradet(beslut: Beslut) -> dict | None:
    prop = _huvuddokument(beslut)
    if not prop or prop.typ != "prop":
        return None
    for a in prop.avsnitt:
        block = a.text.split("\n\n")
        for i, b in enumerate(block):
            if not (_LR_RUBRIK.match(b) or "Lagrådets yttrande finns i bilaga" in b):
                continue
            stycken = [b] if not b.startswith("### ") else []
            for nasta in block[i + 1:i + 8]:
                if nasta.startswith("### "):
                    break
                stycken.append(nasta)
            alla = meningar(" ".join(stycken))
            innehall = [m for m in alla if not _LR_RUTIN.search(m) and "Lagråd" in m]
            text = " ".join(alla)
            if _LR_KRITISK.search(text):
                status = "kritiskt"
            elif _LR_INTE_HORT.search(text) and not innehall:
                status = "inte_hort"
            elif m := _LR_FOLJER.search(text):
                status = {"inte ": "foljer_inte", "delvis ": "foljer_delvis", "i huvudsak ": "foljer_i_huvudsak"}.get(m.group(1).lower(), "foljer")
            elif _LR_POSITIV.search(text):
                status = "utan_erinran"
            elif innehall:
                status = "synpunkter"
            elif _LR_INTE_HORT.search(text):
                status = "inte_hort"
            else:
                continue
            return {"status": status, "text": LAGRADET_STATUS[status],
                    "meningar": (innehall or [m for m in alla if _LR_INTE_HORT.search(m)])[:3], "avsnitt": a.nr or ""}
    # Inget eget avsnitt – leta efter meningen om att Lagrådet inte hörts.
    for a in prop.avsnitt:
        for m in meningar(a.text[:200000]):
            if _LR_INTE_HORT.search(m) and len(m) < 400:
                return {"status": "inte_hort", "text": LAGRADET_STATUS["inte_hort"], "meningar": [m], "avsnitt": a.nr or ""}
    return None


# --- EU-rätt -------------------------------------------------------------------------

_EU_AKT = re.compile(
    r"\b(direktiv|förordning|rambeslut|genomförandeförordning|delegerad förordning)\s+"
    r"(?:\((EU|EG|EEG|Euratom)\)\s*(?:nr\s*)?(\d{1,4})/(\d{1,4})|(?:nr\s*)?(\d{2,4})/(\d{1,4})/(EU|EG|EEG|Euratom|RIF))",
    re.I,
)
_EU_GENOMFOR = re.compile(
    r"(genomför|genomförande|anpass|komplettera|uppfyll|bygger på|krävs för|följer av)[^.]{0,200}"
    r"(EU[-:]|EU:s|direktiv|Europaparlament|unionsrätt|förordning \((EU|EG)\))"
    r"|(EU[-:]|EU:s )\w*(direktiv|förordning)|Europaparlamentet och rådet antog",
    re.I,
)


def _eu_url(slag: str, ar: str, nr: str) -> str:
    ar = ("19" + ar if int(ar) > 50 else "20" + ar) if len(ar) == 2 else ar
    typ = "dir" if slag.lower() == "direktiv" else "reg" if "förordning" in slag.lower() else "dec_framw"
    return f"https://eur-lex.europa.eu/eli/{typ}/{ar}/{int(nr)}/oj"


def _eu_akt(m: re.Match) -> tuple[str, str]:
    slag = m.group(1).lower()
    if m.group(2):  # direktiv (EU) 2022/2555, förordning (EU) nr 910/2014, förordning (EG) nr 1907/2006
        a, b = m.group(3), m.group(4)
        # Direktiv numreras år/nummer. Förordningar numrerades nummer/år fram till 2015
        # (de skrivs då "(EG) nr 1907/2006" eller "(EU) nr 910/2014").
        gammal_forordning = slag != "direktiv" and (m.group(2).upper() in ("EG", "EEG") or " nr" in m.group(0))
        ar, nr = (b, a) if gammal_forordning else (a, b)
        namn = f"{m.group(1)} ({m.group(2)}) {m.group(3)}/{m.group(4)}"
    else:  # direktiv 2011/36/EU, direktiv 92/43/EEG
        ar, nr = m.group(5), m.group(6)
        namn = f"{m.group(1)} {m.group(5)}/{m.group(6)}/{m.group(7)}"
    try:
        url = _eu_url(slag, ar, nr)
    except ValueError:
        url = ""
    return namn[0].lower() + namn[1:], url


def eu(beslut: Beslut) -> dict | None:
    prop = _huvuddokument(beslut)
    if not prop or prop.typ != "prop":
        return None
    akter: Counter = Counter()
    urls: dict[str, str] = {}
    for a in prop.avsnitt:
        for m in _EU_AKT.finditer(a.text):
            namn, url = _eu_akt(m)
            akter[namn] += 1
            urls[namn] = url
    genomfor = next((m for m in meningar(prop.sammanfattning or "") if _EU_GENOMFOR.search(m)), None)
    if not genomfor and not akter:
        return None
    return {"genomfor": bool(genomfor), "mening": genomfor or "",
            "akter": [{"namn": n, "antal": k, "url": urls[n]} for n, k in akter.most_common(5)]}


def berakna(db: Session, beslut: Beslut) -> Regelfakta:
    rf = db.scalar(select(Regelfakta).where(Regelfakta.beslut_id == beslut.id)) or Regelfakta(beslut_id=beslut.id)
    db.add(rf)
    rader = ikraft(beslut)
    rf.ikraft, rf.forsta_ikraft = rader, forsta_ikraft(rader)
    rf.belopp = belopp(beslut)
    rf.remiss, rf.remiss_antal = remiss(beslut)
    rf.lagradet = lagradet(beslut)
    rf.lagradet_status = rf.lagradet["status"] if rf.lagradet else None
    rf.eu = eu(beslut)
    rf.eu_genomfor = bool(rf.eu and rf.eu["genomfor"])
    if beslut.id:
        for gammal in db.scalars(select(Lagandring).where(Lagandring.beslut_id == beslut.id)).all():
            db.delete(gammal)
        for lag in lagar(beslut):
            db.add(Lagandring(beslut_id=beslut.id, **lag))
    rf.version = VERSION
    return rf


def berakna_saknade(db: Session, max_antal: int = 200, alla: bool = False, sats: int = 20) -> int:
    """Räknar fram fakta för beslut som saknar dem (eller har en äldre version).

    Besluten hanteras i små satser och sessionen töms mellan dem, så att inte alla
    dokumenttexter ligger i minnet samtidigt (Renders gratisplan har 512 MB)."""
    fraga = select(Beslut.id).order_by(Beslut.id)
    if not alla:
        klara = select(Regelfakta.beslut_id).where(Regelfakta.version >= VERSION)
        fraga = fraga.where(Beslut.id.not_in(klara))
    ids = db.scalars(fraga.limit(max_antal)).all()
    for i in range(0, len(ids), sats):
        satsen = db.scalars(
            select(Beslut).where(Beslut.id.in_(ids[i:i + sats]))
            .options(selectinload(Beslut.dokument).selectinload(Dokument.avsnitt))
        ).all()
        for b in satsen:
            berakna(db, b)
        db.commit()
        db.expunge_all()
    return len(ids)
