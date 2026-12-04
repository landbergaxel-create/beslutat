"""JSON-API för Budget-sidan: /api/budget/..."""
from __future__ import annotations

import re
from datetime import date

import httpx
from fastapi import APIRouter, HTTPException, Query

from . import kolada, statsbudget
from .kpis import CURATED

router = APIRouter(prefix="/api/budget", tags=["budget"])

KPI_RE = re.compile(r"^[A-Z]\d{5}$")
UNIT_RE = re.compile(r"^\d{4}$")


def _split(raw: str, pattern: re.Pattern, what: str, limit: int) -> list[str]:
    items = [x.strip() for x in raw.split(",") if x.strip()]
    if not items or len(items) > limit or not all(pattern.match(x) for x in items):
        raise HTTPException(400, f"Ogiltig lista med {what}")
    return items


def _years(raw: str | None, n: int = 6) -> list[str]:
    if raw:
        return _split(raw, UNIT_RE, "år", 20)
    last = date.today().year - 1
    return [str(y) for y in range(last - n + 1, last + 1)]


async def _kolada(coro):
    try:
        return await coro
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Kunde inte nå Kolada: {e}") from e


@router.get("/units")
async def units(type: str = Query("K", pattern="^[KL]$")):
    allu = await _kolada(kolada.units())
    riket = next((u for u in allu if u["id"] == kolada.RIKET), None)
    rows = sorted((u for u in allu if u["type"] == type and u["id"] != kolada.RIKET), key=lambda u: u["title"])
    return {"units": rows, "riket": riket}


@router.get("/curated")
async def curated(type: str = Query("K", pattern="^[KL]$")):
    try:
        catalog = {k["id"]: k for k in await kolada.kpi_catalog()}
    except httpx.HTTPError:
        catalog = {}
    return [{**catalog.get(c["id"], {"id": c["id"], "title": c["short"]}), **c} for c in CURATED[type]]


@router.get("/kpis")
async def kpis(type: str = Query("K", pattern="^[KL]$"), q: str = ""):
    words = [w for w in q.lower().split() if w]
    found = []
    for k in await _kolada(kolada.kpi_catalog()):
        if k.get("municipality_type") not in (type, "A"):
            continue
        hay = f"{k['id']} {k.get('title', '')} {k.get('operating_area', '')}".lower()
        if all(w in hay for w in words):
            found.append(k)
            if len(found) >= 40:
                break
    return found


@router.get("/data")
async def data(kpis: str, type: str = Query("K", pattern="^[KL]$"), years: str | None = None):
    kpi_ids = _split(kpis, KPI_RE, "nyckeltal", 40)
    yrs = _years(years, 2)
    raw = await _kolada(kolada.data(kpi_ids, yrs))
    valid = {u["id"] for u in await _kolada(kolada.units()) if u["type"] == type} | {kolada.RIKET}
    return {k: {u: v for u, v in per_unit.items() if u in valid} for k, per_unit in raw.items()}


@router.get("/unit/{unit_id}")
async def unit(unit_id: str, years: str | None = None, kpis: str | None = None):
    if not UNIT_RE.match(unit_id):
        raise HTTPException(400, "Ogiltigt enhets-id")
    info = next((u for u in await _kolada(kolada.units()) if u["id"] == unit_id), None)
    if not info:
        raise HTTPException(404, "Okänd kommun eller region")
    t = "L" if info["type"] == "L" else "K"
    ids = _split(kpis, KPI_RE, "nyckeltal", 40) if kpis else [c["id"] for c in CURATED[t]]
    yrs = _years(years, 6)
    values = await _kolada(kolada.data(ids, yrs, [unit_id, kolada.RIKET]))
    return {"unit": info, "years": yrs, "data": values}


@router.get("/statsbudget")
async def stats_budget():
    return statsbudget.rows()
