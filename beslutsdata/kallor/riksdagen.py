"""Källa: Riksdagens öppna data (https://data.riksdagen.se).

Flöde per betänkande:
  1. dokumentlista?doktyp=bet      -> lista över betänkanden (titel, sammanfattning)
  2. dokumentstatus/{dok_id}.json  -> beslutspunkter + beslutsdatum
  3. voteringlista?bet=..&rm=..    -> varje ledamots röst (bara om det voterats)
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from datetime import date
from typing import Any, Iterator

import httpx

from ..text import html_till_text
from ..dokumenttext import tolka
from .base import (
    AvsnittData,
    BeslutData,
    DokumentData,
    TextData,
    Kalla,
    OrganInfo,
    PunktData,
    RostData,
    VoteringData,
    registrera,
)

BAS_URL = "https://data.riksdagen.se"

UTSKOTT = {
    "AU": "Arbetsmarknadsutskottet",
    "CU": "Civilutskottet",
    "FiU": "Finansutskottet",
    "FöU": "Försvarsutskottet",
    "JuU": "Justitieutskottet",
    "KU": "Konstitutionsutskottet",
    "KrU": "Kulturutskottet",
    "MJU": "Miljö- och jordbruksutskottet",
    "NU": "Näringsutskottet",
    "SkU": "Skatteutskottet",
    "SfU": "Socialförsäkringsutskottet",
    "SoU": "Socialutskottet",
    "TU": "Trafikutskottet",
    "UbU": "Utbildningsutskottet",
    "UU": "Utrikesutskottet",
    "UFöU": "Sammansatta utrikes- och försvarsutskottet",
    "JuSoU": "Sammansatta justitie- och socialutskottet",
}


def _lista(v: Any) -> list:
    """API:et returnerar ett objekt i stället för en lista när det bara finns en träff."""
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _partier(s: str | None) -> str | None:
    """'"S","V","MP"' -> 'S, V, MP'"""
    if not s:
        return None
    partier = re.findall(r"[A-ZÅÄÖ]{1,3}", s)
    return ", ".join(dict.fromkeys(partier)) or None


def _datum(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


@registrera
class Riksdagen(Kalla):
    kod = "riksdagen"
    organ = OrganInfo(kod="riksdagen", namn="Sveriges riksdag", typ="riksdag")

    def __init__(self, client: httpx.Client | None = None, paus: float = 0.2):
        self.client = client or httpx.Client(
            base_url=BAS_URL,
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "beslutsdata/0.1"},
        )
        self.paus = paus  # var snäll mot API:et

    # --- HTTP ---------------------------------------------------------------

    def _get(self, path: str, params: dict | None = None) -> dict:
        for forsok in range(4):
            try:
                r = self.client.get(path, params={**(params or {}), "utformat": "json"})
                r.raise_for_status()
                if self.paus:
                    time.sleep(self.paus)
                return r.json()
            except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as e:
                # ValueError: tomt eller trasigt JSON-svar, som API:t ibland ger tillfälligt.
                if forsok == 3 or (
                    isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500
                ):
                    raise
                time.sleep(2**forsok)
        raise RuntimeError("oåtkomligt")

    def _get_html(self, path: str) -> str:
        for forsok in range(4):
            try:
                r = self.client.get(path)
                r.raise_for_status()
                if self.paus:
                    time.sleep(self.paus)
                return r.text
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if forsok == 3 or (isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500):
                    raise
                time.sleep(2**forsok)
        raise RuntimeError("oåtkomligt")

    # --- Dokument -------------------------------------------------------------

    def _text_ur_html(self, html: str, beteckning: str | None) -> TextData:
        t = tolka(html, beteckning)
        return TextData(
            sammanfattning=t.sammanfattning,
            avsnitt=[AvsnittData(rubrik=a.rubrik, text=a.text, nr=a.nr, niva=a.niva, sida=a.sida) for a in t.avsnitt],
        )

    def _debatt(self, rm: str, bet: str, dok_id: str) -> TextData:
        """Alla anföranden i kammarens debatt om betänkandet."""
        data = self._get("/anforandelista/", {"rm": rm, "beteckning": bet, "sz": 500})["anforandelista"]
        anforanden = [a for a in _lista(data.get("anforande")) if a.get("rel_dok_id") == dok_id]
        anforanden.sort(key=lambda a: (a.get("dok_id") or "", int(a.get("anforande_nummer") or 0)))
        avsnitt = []
        for a in anforanden:
            nr = a.get("anforande_nummer")
            hel = self._get(f"/anforande/{a['dok_id']}-{nr}.json")["anforande"]
            stycken = [html_till_text(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", hel.get("anforandetext") or "", flags=re.S | re.I)]
            text = "\n\n".join(p for p in stycken if p) or html_till_text(hel.get("anforandetext"))
            if not text or (a.get("talare") or "").isupper():  # talmannens korta inpass
                continue
            avsnitt.append(AvsnittData(
                rubrik=a.get("talare") or "", text=text, nr=str(nr),
                niva=2 if a.get("replik") == "J" else 1, parti=a.get("parti") or None,
            ))
        return TextData(sammanfattning=None, avsnitt=avsnitt)

    def _propinfo(self, dok_id: str, rm: str, nr: str) -> tuple[str | None, str | None, date | None]:
        """(departement, ansvarigt statsråd, datum) för en proposition eller skrivelse.
        Statsrådet står i raden med departementet inom parentes, t.ex. "Nina Larsson (Utbildningsdepartementet)"."""
        try:
            data = self._get("/dokumentlista/", {"doktyp": "prop", "rm": rm, "bet": nr})["dokumentlista"]
        except (httpx.HTTPError, ValueError, KeyError):
            return None, None, None
        dok = next((d for d in _lista(data.get("dokument")) if d.get("dok_id") == dok_id), None)
        if not dok:
            return None, None, None
        departement = dok.get("organ") or None
        statsrad = None
        m = re.search(r"\n\s*([^\n(]{3,60}?)\s*\(([^)\n]*(?:departementet|Statsrådsberedningen))\)", dok.get("summary") or "")
        if m:
            statsrad = m.group(1).strip()
            departement = departement or m.group(2)
        return departement, statsrad, _datum(dok.get("datum"))

    def _dokument(self, dok_id: str, rm: str, bet: str, status: dict, beslutsdatum) -> list[DokumentData]:
        dokument: list[DokumentData] = []
        info = status.get("dokument") or {}
        bet_html = info.get("html") or ""
        # Betänkandet självt – HTML:en finns redan i dokumentstatus.
        dokument.append(DokumentData(
            extern_id=dok_id, typ="bet", titel=info.get("titel") or bet, beteckning=f"{rm}:{bet}",
            datum=_datum(info.get("datum")), pdf_url=f"{BAS_URL}/dokument/{dok_id}.pdf",
            webb_url=f"https://www.riksdagen.se/sv/dokument-och-lagar/dokument/betankande/_{dok_id.lower()}/",
            hamta_text=(lambda h=bet_html: self._text_ur_html(h, f"{rm}:{bet}")) if bet_html else None,
        ))
        for r in _lista((status.get("dokreferens") or {}).get("referens")):
            if r.get("referenstyp") not in ("behandlar", "rskr") or not r.get("ref_dok_id"):
                continue
            rid, rtyp = r["ref_dok_id"], (r.get("ref_dok_typ") or "").lower()
            rbet = f"{r.get('ref_dok_rm')}:{r.get('ref_dok_bet')}" if r.get("ref_dok_rm") else r.get("ref_dok_bet")
            if rtyp == "prop":
                typ = "skr" if (r.get("uppgift") or "").startswith("Skrivelse") else "prop"
            elif rtyp in ("mot", "rskr"):
                typ = rtyp
            else:
                continue
            departement = statsrad = datum = None
            if typ in ("prop", "skr") and r.get("ref_dok_rm") and r.get("ref_dok_bet"):
                departement, statsrad, datum = self._propinfo(rid, r["ref_dok_rm"], r["ref_dok_bet"])
            dokument.append(DokumentData(
                extern_id=rid, typ=typ, beteckning=rbet, departement=departement, statsrad=statsrad, datum=datum,
                titel=r.get("ref_dok_titel") or r.get("uppgift") or rid,
                undertitel=r.get("ref_dok_subtitel") or None,
                pdf_url=f"{BAS_URL}/dokument/{rid}.pdf",
                webb_url=f"{BAS_URL}/dokument/{rid}.html",
                hamta_text=(lambda rid=rid, rbet=rbet: self._text_ur_html(self._get_html(f"/dokument/{rid}.html"), rbet))
                if typ in ("prop", "skr") else None,
            ))
        if beslutsdatum:
            dokument.append(DokumentData(
                extern_id=f"debatt-{dok_id}", typ="debatt", titel="Debatten i kammaren", datum=beslutsdatum,
                hamta_text=lambda: self._debatt(rm, bet, dok_id),
            ))
        ordning = {"prop": 0, "skr": 0, "bet": 1, "debatt": 2, "mot": 3, "rskr": 4}
        return sorted(dokument, key=lambda d: ordning.get(d.typ, 9))

    # --- Publikt gränssnitt -------------------------------------------------

    def hamta(
        self,
        rm: str | None = None,
        fran: str | None = None,
        tom: str | None = None,
        max_antal: int | None = None,
        beteckningar: list[str] | None = None,
        **_,
    ) -> Iterator[BeslutData]:
        """Hämta betänkanden.

        rm:   riksmöte, t.ex. "2025/26"
        fran/tom: datumintervall "ÅÅÅÅ-MM-DD"
        max_antal: stoppa efter så här många (bra vid test)
        beteckningar: hämta just dessa, t.ex. ["2026/27:JuU4"] (för att uppdatera
                      beslut som ännu inte fattats)
        """
        antal = 0
        if beteckningar is not None:
            dokument = self._lista_beteckningar(beteckningar)
        else:
            dokument = self._lista_betankanden(rm=rm, fran=fran, tom=tom)
        for dok in dokument:
            yield self._hamta_betankande(dok)
            antal += 1
            if max_antal and antal >= max_antal:
                return

    # --- Internt ------------------------------------------------------------

    def _lista_betankanden(self, rm=None, fran=None, tom=None) -> Iterator[dict]:
        params: dict[str, Any] = {
            "doktyp": "bet",
            "sort": "datum",
            "sortorder": "desc",
            "sz": 100,
        }
        if rm:
            params["rm"] = rm
        if fran:
            params["from"] = fran
        if tom:
            params["tom"] = tom

        sida = 1
        while True:
            data = self._get("/dokumentlista/", {**params, "p": sida})["dokumentlista"]
            for dok in _lista(data.get("dokument")):
                yield dok
            if sida >= int(data.get("@sidor") or 1):
                return
            sida += 1

    def hamta_personer(self) -> dict[str, dict]:
        """Uppgifter om alla ledamöter, nyckel = intressent_id."""
        data = self._get("/personlista/", {"rdlstatus": "samtliga"})["personlista"]
        resultat = {}
        for p in _lista(data.get("person")):
            if not p.get("intressent_id"):
                continue
            try:
                fodd = int(p.get("fodd_ar") or 0) or None
            except ValueError:
                fodd = None
            resultat[p["intressent_id"]] = {
                # Nuvarande parti och valkrets (tomt för den som lämnat riksdagen)
                **({"parti": p["parti"]} if p.get("parti") else {}),
                **({"valkrets": p["valkrets"]} if p.get("valkrets") else {}),
                "fodd_ar": fodd,
                "kon": p.get("kon") or None,
                "bild_url": p.get("bild_url_192") or None,
                "status": p.get("status") or None,
            }
        return resultat

    def _lista_beteckningar(self, beteckningar: list[str]) -> Iterator[dict]:
        for b in beteckningar:
            rm, _, bet = b.partition(":")
            data = self._get("/dokumentlista/", {"doktyp": "bet", "rm": rm, "bet": bet})["dokumentlista"]
            for dok in _lista(data.get("dokument")):
                if dok.get("beteckning") == bet:
                    yield dok
                    break

    def _hamta_betankande(self, dok: dict) -> BeslutData:
        dok_id = dok["dok_id"]
        status = self._get(f"/dokumentstatus/{dok_id}.json")["dokumentstatus"]
        info = status.get("dokument") or {}
        rm = info.get("rm") or dok.get("rm")
        bet = info.get("beteckning") or dok.get("beteckning")

        # BES = beslut i kammaren. Status "inträffat" eller "planerat".
        beslutsdatum = planerat = None
        for akt in _lista((status.get("dokaktivitet") or {}).get("aktivitet")):
            if akt.get("kod") == "BES":
                if (akt.get("status") or "").lower() == "planerat":
                    planerat = _datum(akt.get("datum"))
                else:
                    beslutsdatum = _datum(akt.get("datum"))
        if beslutsdatum:
            planerat = None
        uppgifter = {u.get("kod"): u.get("text") for u in _lista((status.get("dokuppgift") or {}).get("uppgift"))}

        forslag = _lista((status.get("dokutskottsforslag") or {}).get("utskottsforslag"))

        # Reservationer = partier som föreslår något annat än utskottet. Finns i
        # dokmotforslag redan innan beslutet (då brukar det bli omröstning).
        reservationer: dict[str, list[str]] = defaultdict(list)
        for m in _lista((status.get("dokmotforslag") or {}).get("motforslag")):
            if (m.get("typ") or "").lower() == "reservation":
                punkt = str(m.get("utskottsforslag_punkt") or "")
                reservationer[punkt] += (_partier(m.get("partier")) or "").split(", ")
        voteringar = self._hamta_voteringar(rm, bet) if any(
            f.get("votering_id") for f in forslag
        ) else {}

        punkter = []
        for f in forslag:
            nr = str(f.get("punkt") or "")
            punkter.append(
                PunktData(
                    nummer=nr or None,
                    rubrik=f.get("rubrik"),
                    forslag=html_till_text(f.get("forslag")),
                    beslutstyp=f.get("beslutstyp") or None,
                    utfall=f.get("vinnare") or None,
                    reservationer=", ".join(dict.fromkeys(p for p in reservationer.get(nr, []) if p))
                    or _partier(f.get("motforslag_partier")),
                    voteringar=voteringar.get(nr, []),
                )
            )

        return BeslutData(
            extern_id=dok_id,
            typ="betänkande",
            titel=info.get("titel") or dok.get("titel") or bet,
            beteckning=f"{rm}:{bet}" if rm and bet else bet,
            sammanfattning=html_till_text(dok.get("summary")) or None,
            period=rm,
            ansvarig=UTSKOTT.get(organ, organ) if (organ := info.get("organ") or dok.get("organ")) else None,
            beslutsdatum=beslutsdatum,
            planerat_beslut=planerat,
            utfall=html_till_text(uppgifter.get("beslutssammanfattningusk")) or None,
            kammarbeslut=html_till_text(uppgifter.get("rdbeslut")) or None,
            url=f"https://www.riksdagen.se/sv/dokument-och-lagar/dokument/betankande/_{dok_id.lower()}/",
            punkter=punkter,
            dokument=self._dokument(dok_id, rm, bet, status, beslutsdatum),
        )

    def _hamta_voteringar(self, rm: str, bet: str) -> dict[str, list[VoteringData]]:
        """Returnerar {punktnummer: [VoteringData, ...]}."""
        data = self._get(
            "/voteringlista/", {"rm": rm, "bet": bet, "sz": 10000}
        )["voteringlista"]

        per_votering: dict[str, VoteringData] = {}
        punkt_for: dict[str, str] = {}
        for rad in _lista(data.get("votering")):
            vid = (rad.get("votering_id") or "").lower()
            if vid not in per_votering:
                per_votering[vid] = VoteringData(extern_id=vid, avser=rad.get("avser"))
                punkt_for[vid] = str(rad.get("punkt") or "")
            per_votering[vid].roster.append(
                RostData(
                    person_extern_id=rad.get("intressent_id"),
                    namn=rad.get("namn") or "",
                    parti=rad.get("parti") or None,
                    rost=rad.get("rost") or "",
                    valkrets=rad.get("valkrets") or None,
                )
            )

        resultat: dict[str, list[VoteringData]] = defaultdict(list)
        for vid, v in per_votering.items():
            resultat[punkt_for[vid]].append(v)
        return resultat
