"""Klient mot Koladas öppna API (v3) med enkel cache i SQLite.

Kolada: https://api.kolada.se/v3 – ingen API-nyckel krävs.
Svaren cachas så att sidan blir snabb och Kolada inte belastas i onödan.
Cachen är en separat SQLite-fil (inte sajtens databas). Försvinner den, till
exempel vid omstart på Render, byggs den upp igen vid nästa besök.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

import httpx

BASE = os.environ.get("KOLADA_BASE", "https://api.kolada.se/v3").rstrip("/")
CACHE_PATH = Path(os.environ.get("KOLADA_CACHE", Path(tempfile.gettempdir()) / "beslutat-kolada.sqlite"))
DAY = 24 * 3600
RIKET = "0000"

# Testerna sätter en httpx.MockTransport här, så att inget går ut på nätet.
transport: httpx.AsyncBaseTransport | None = None


def _db() -> sqlite3.Connection:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CACHE_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL)")
    return con


def _cache_get(key: str, ttl: float):
    with _db() as con:
        row = con.execute("SELECT value, fetched FROM cache WHERE key = ?", (key,)).fetchone()
    if row and time.time() - row[1] < ttl:
        return json.loads(row[0])
    return None


def _cache_set(key: str, value) -> None:
    with _db() as con:
        con.execute("REPLACE INTO cache VALUES (?, ?, ?)", (key, json.dumps(value), time.time()))


def rensa_cache() -> None:
    with _db() as con:
        con.execute("DELETE FROM cache")


async def _get_all(path: str) -> list[dict]:
    """Hämtar alla sidor för en Kolada-endpoint (följer next_url)."""
    url: str | None = f"{BASE}{path}"
    params: dict | None = {"per_page": 5000}
    out: list[dict] = []
    async with httpx.AsyncClient(timeout=90, transport=transport) as client:
        while url:
            r = await client.get(url, params=params)
            r.raise_for_status()
            body = r.json()
            out.extend(body.get("values", []))
            url, params = body.get("next_url"), None
    return out


async def units() -> list[dict]:
    """Alla kommuner (K) och regioner (L), plus Riket (0000)."""
    cached = _cache_get("units", 7 * DAY)
    if cached is not None:
        return cached
    rows = [{"id": u["id"], "title": u["title"], "type": u["type"]} for u in await _get_all("/municipality")]
    _cache_set("units", rows)
    return rows


async def kpi_catalog() -> list[dict]:
    """Hela Koladas nyckeltalskatalog (cirka 5 000+ nyckeltal)."""
    cached = _cache_get("kpis", 7 * DAY)
    if cached is not None:
        return cached
    keep = ("id", "title", "description", "municipality_type", "operating_area", "is_divided_by_gender")
    rows = [{k: kpi.get(k) for k in keep} for kpi in await _get_all("/kpi")]
    _cache_set("kpis", rows)
    return rows


def _total(item: dict):
    """Plockar totalvärdet (kön T) ur ett datapunkt-objekt."""
    for v in item.get("values") or []:
        if v.get("gender") == "T":
            return v.get("value")
    return None


def _merge(items: list[dict], into: dict) -> dict:
    for it in items:
        val = _total(it)
        if val is None:
            continue
        into.setdefault(it["kpi"], {}).setdefault(it["municipality"], {})[str(it["period"])] = val
    return into


async def data(kpis: list[str], years: list[str], units_: list[str] | None = None) -> dict:
    """Returnerar {kpi: {enhet: {år: värde}}}. Utan units_ hämtas alla enheter."""
    out: dict = {}
    for i in range(0, len(kpis), 20):  # håll URL:erna lagom långa
        chunk = kpis[i:i + 20]
        path = f"/data/kpi/{','.join(chunk)}"
        if units_:
            path += f"/municipality/{','.join(units_)}"
        path += f"/year/{','.join(years)}"
        cached = _cache_get(path, DAY)
        if cached is None:
            cached = await _get_all(path)
            _cache_set(path, cached)
        _merge(cached, out)
    return out
