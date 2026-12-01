"""Gör om Riksdagens dokument-HTML till läsbar text uppdelad i avsnitt.

Riksdagen levererar två sorters HTML:

* **Strukturerad** (betänkanden m.fl.): riktiga rubriker (h2/h3) och stycken
  med klassnamn som "Avsnittsrubrik", "R4", "Punktlista…".
* **Omvandlad från PDF** (propositioner, skrivelser): ett <DIV id="page_N"> per
  PDF-sida och ett <P> per stycke, med sidnummer och sidhuvuden ("Prop.
  2025/26:292") mitt i texten. Avsnitten hittas med hjälp av dokumentets
  innehållsförteckning.

Resultatet är en lista med Avsnitt. Avsnittens text består av block åtskilda av
en tom rad. Ett block som börjar med "### " är en underrubrik.
"""
from __future__ import annotations

import html as htmlmod
import re
from dataclasses import dataclass, field


@dataclass
class Avsnitt:
    nr: str | None
    rubrik: str
    niva: int = 1
    sida: int | None = None  # sida i PDF:en (1-baserad)
    block: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(self.block)


@dataclass
class Dokumenttext:
    sammanfattning: str | None
    avsnitt: list[Avsnitt]


# --- Hjälpfunktioner ---------------------------------------------------------

_TAGG = re.compile(r"<[^>]+>")
_BLANK = re.compile(r"\s+")
# Avstavning i PDF-text: "bestäm- melser" -> "bestämmelser", men inte "skol- och förskola".
_AVSTAVNING = re.compile(
    r"(\w)- (?!(?:och|eller|samt|respektive|resp\.|till|som|men|eller)\b)([a-zåäöé])"
)


def _ren(fragment: str, tagg_blir: str = " ") -> str:
    """Text ur ett HTML-fragment. I strukturerad HTML kan <span> dela ett ord,
    så där ersätts taggar med ingenting; i PDF-HTML skiljer de celler/ord åt."""
    t = re.sub(r"<br\s*/?>", " ", fragment, flags=re.I)
    t = _TAGG.sub(tagg_blir, t)
    t = htmlmod.unescape(t).replace("\xa0", " ").replace("\xad", "")
    return _BLANK.sub(" ", t).strip()


def _norm(t: str) -> str:
    return re.sub(r"[^0-9a-zåäöéü]", "", t.lower())


def _avstava(t: str) -> str:
    return _AVSTAVNING.sub(r"\1\2", t)


def tolka(html: str, beteckning: str | None = None) -> Dokumenttext:
    """Välj tolkning efter vilken sorts HTML det är."""
    if re.search(r'<DIV id="page_\d+"', html, flags=re.I):
        return _tolka_pdf(html, beteckning)
    return _tolka_strukturerad(html)


def sammanfattning_ur(avsnitt: list[Avsnitt]) -> str | None:
    for a in avsnitt:
        r = a.rubrik.lower()
        if "huvudsakliga innehåll" in r or r == "sammanfattning":
            return a.text or None
    return None


# --- Strukturerad HTML -------------------------------------------------------

_ELEMENT = re.compile(r"<(h[1-6]|p)\b([^>]*)>(.*?)</\1>", re.I | re.S)
_UNDERRUBRIK = {"R1", "R2", "R3", "R4", "R5", "R6", "R7", "Normalrutafet", "Rubrik2bilaga"}


def _tolka_strukturerad(html: str) -> Dokumenttext:
    avsnitt: list[Avsnitt] = []
    aktuellt: Avsnitt | None = None
    startat = False
    vantande_nr: str | None = None  # "1." före en reservationsrubrik
    vantande_bilaga: str | None = None

    def nytt(rubrik: str, niva: int, nr: str | None = None) -> Avsnitt:
        nonlocal aktuellt
        aktuellt = Avsnitt(nr=nr, rubrik=rubrik, niva=niva)
        avsnitt.append(aktuellt)
        return aktuellt

    for m in _ELEMENT.finditer(html):
        tagg, attr, inre = m.group(1).lower(), m.group(2), m.group(3)
        klass_m = re.search(r'class="([^"]+)"', attr)
        klass = klass_m.group(1) if klass_m else ""
        text = _ren(inre, "")
        if not text:
            continue
        if klass == "Sammanfattning" or klass == "Avsnittsrubrik":
            startat = True
        if not startat or klass.startswith("TOC") or klass.startswith("Innehllsf"):
            continue

        if klass in ("Sammanfattning", "Avsnittsrubrik"):
            nytt(text, 1)
        elif klass == "Bilaga":
            vantande_bilaga = text
        elif klass == "Bilagerubrik":
            nytt(f"{vantande_bilaga}: {text}" if vantande_bilaga else text, 1)
            vantande_bilaga = None
        elif tagg == "h2" or klass in ("Reservationsrubrik", "Srskiltyttranderubrik"):
            nytt(text, 2, nr=vantande_nr)
            vantande_nr = None
        elif tagg in ("h3", "h4"):
            nytt(text, 3)
        elif klass.startswith("NormalNoll") and re.fullmatch(r"\d+\.", text):
            vantande_nr = text.rstrip(".")
        elif aktuellt is None:
            continue
        elif klass in _UNDERRUBRIK:
            aktuellt.block.append("### " + text)
        else:
            aktuellt.block.append(text)

    # Slå ihop rader som hör till samma ruta ("Normalruta" delas ibland i två stycken).
    for a in avsnitt:
        a.block = _sla_ihop(a.block)
    return Dokumenttext(sammanfattning=sammanfattning_ur(avsnitt), avsnitt=avsnitt)


def _sla_ihop(block: list[str]) -> list[str]:
    ut: list[str] = []
    for b in block:
        if ut and not ut[-1].startswith("### ") and not b.startswith(("### ", "•", "–"))\
                and not re.search(r"[.:;!?)”]$", ut[-1]) and b[:1].islower():
            ut[-1] = f"{ut[-1]} {b}"
        else:
            ut.append(b)
    return ut


# --- HTML omvandlad från PDF -------------------------------------------------

_PDF_TOKEN = re.compile(r'<DIV id="page_(\d+)"|<P\b[^>]*>(.*?)</P>', re.I | re.S)
_TOC_POST = re.compile(
    r"(?:^|¶ )(\d{1,2}(?:\.\d{1,2}){0,3}|Bilaga \d{1,2})(?: ¶)? (.+?)(?: ?\.){3,} ?(?:¶ )?(\d{1,4})(?= ¶|$)"
)


def _tolka_pdf(html: str, beteckning: str | None) -> Dokumenttext:
    # 1. Alla stycken med sitt PDF-sidnummer.
    rader: list[tuple[int, str]] = []
    sida = 1
    for m in _PDF_TOKEN.finditer(html):
        if m.group(1):
            sida = int(m.group(1))
            continue
        t = _ren(m.group(2))
        if t:
            rader.append((sida, t))

    # Sidhuvudet ("Prop. 2025/26:292") förekommer inne i löptexten.
    if beteckning:
        sidhuvud = re.compile(r"\s*\b(?:Prop|Skr|Bet)\.\s*" + re.escape(beteckning) + r"\b\s*")
        rader = [(s, sidhuvud.sub(" ", t).strip()) for s, t in rader]
        rader = [(s, t) for s, t in rader if t]

    # 2. Innehållsförteckningen.
    toc_start = next((i for i, (_, t) in enumerate(rader) if t == "Innehållsförteckning"), None)
    sammanfattning = None
    toc: list[tuple[str, str]] = []
    kropp_start = 0
    if toc_start is not None:
        # "huvudsakliga innehåll" står före innehållsförteckningen
        huvud = next((i for i, (_, t) in enumerate(rader[:toc_start]) if "huvudsakliga innehåll" in t.lower()), None)
        if huvud is not None:
            sammanfattning = "\n\n".join(_stycken([t for _, t in rader[huvud + 1:toc_start]])) or None

        toc_sida = rader[toc_start][0]
        i = toc_start + 1
        while i < len(rader):
            s = rader[i][0]
            if s > toc_sida and not any(".." in t for ss, t in rader[i:i + 40] if ss == s):
                break  # första sidan utan prickade ledare = brödtexten börjar
            toc_sida = s
            i += 1
        kropp_start = i
        tocstrang = " ¶ ".join(t for _, t in rader[toc_start + 1:kropp_start])
        for m in _TOC_POST.finditer(tocstrang):
            rubrik = m.group(2).replace(" ¶ ", " ").replace("¶", "").strip(" .")
            toc.append((m.group(1), _avstava(rubrik)))

    kropp = rader[kropp_start:]

    # 3. Hitta varje rubrik i brödtexten, i ordning.
    starter: list[tuple[int, int, str, str]] = []  # (index, antal rader rubriken tar, nr, rubrik)
    pos = 0
    for nr, rubrik in toc:
        mal = _norm(rubrik)
        for i in range(pos, len(kropp)):
            t = kropp[i][1]
            if t == nr:
                rest, j = "", i + 1
            elif t.startswith(nr + " "):
                rest, j = t[len(nr) + 1:], i + 1
            else:
                continue
            ack = _norm(rest)
            while len(ack) < len(mal) and j < len(kropp) and j - i < 6:
                ack += _norm(kropp[j][1])
                j += 1
            if ack.startswith(mal[:30]) or mal.startswith(ack[:30] or "§"):
                starter.append((i, j - i, nr, rubrik))
                pos = j
                break

    avsnitt: list[Avsnitt] = []
    if not starter:
        avsnitt.append(Avsnitt(nr=None, rubrik="Hela texten", niva=1, sida=kropp[0][0] if kropp else None,
                               block=_stycken([t for _, t in kropp])))
    else:
        if starter[0][0] > 0:  # text före första rubriken
            avsnitt.append(Avsnitt(nr=None, rubrik="Inledning", niva=1, sida=kropp[0][0],
                                   block=_stycken([t for _, t in kropp[:starter[0][0]]])))
        for k, (i, n, nr, rubrik) in enumerate(starter):
            slut = starter[k + 1][0] if k + 1 < len(starter) else len(kropp)
            niva = 1 if nr.startswith("Bilaga") else nr.count(".") + 1
            avsnitt.append(Avsnitt(nr=nr, rubrik=rubrik, niva=niva, sida=kropp[i][0],
                                   block=_stycken([t for _, t in kropp[i + n:slut]])))
    return Dokumenttext(sammanfattning=sammanfattning, avsnitt=avsnitt)


_MELLANRUBRIK = re.compile(
    r"^(Regeringens (förslag|bedömning)|Skälen för regeringens (förslag|bedömning)|"
    r"(Utredningens|Promemorians|Lagrådets) (förslag|bedömning|yttrande)|Remissinstanserna|Lagrådet)\b"
)


def _stycken(rader: list[str]) -> list[str]:
    """Slår ihop stycken som delats av en sidbrytning och tar bort avstavning.
    Lösa sidnummer tas bort (de behövs dock för att hitta kapitelrubriker, så de
    rensas först här)."""
    ut: list[str] = []
    for t in rader:
        if re.fullmatch(r"\d{1,4}", t):
            continue
        if _MELLANRUBRIK.match(t) and len(t) < 90 and not t.endswith((".", ",")):
            ut.append("### " + t.rstrip(":"))
            continue
        if ut and not ut[-1].startswith("### ") and not re.search(r"[.:;!?)”]$", ut[-1]) and t[:1].islower():
            ut[-1] = f"{ut[-1]} {t}"
        else:
            ut.append(t)
    return [_avstava(t) for t in ut]
