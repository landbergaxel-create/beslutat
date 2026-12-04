"""Läser statsbudgeten från statsbudget.csv (fylls i manuellt, inget API).

Kolumner (semikolon eller komma som avgränsare):
  ar;utgiftsomrade_nr;utgiftsomrade;typ;belopp_mkr;kalla
  - typ: "budget" (beslutad budget) eller "utfall" (faktiskt utfall)
  - belopp_mkr: miljoner kronor, t.ex. 12 345,6 eller 12345.6
"""
from __future__ import annotations

import csv
import os
from pathlib import Path

CSV_PATH = Path(os.environ.get("STATSBUDGET_CSV", Path(__file__).resolve().parent / "statsbudget.csv"))


def _num(s: str | None):
    if not s or not s.strip():
        return None
    s = s.replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def rows(path: Path | None = None) -> list[dict]:
    path = path or CSV_PATH
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return []
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=";,")
    out = []
    for r in csv.DictReader(text.splitlines(), dialect=dialect):
        amount = _num(r.get("belopp_mkr"))
        year = (r.get("ar") or "").strip()
        if amount is None or not year:
            continue
        out.append({
            "ar": year,
            "nr": (r.get("utgiftsomrade_nr") or "").strip(),
            "namn": (r.get("utgiftsomrade") or "").strip(),
            "typ": (r.get("typ") or "budget").strip().lower(),
            "belopp_mkr": amount,
            "kalla": (r.get("kalla") or "").strip(),
        })
    return out
