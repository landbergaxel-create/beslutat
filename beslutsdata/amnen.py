"""Ämnen: vardagliga namn som besökare filtrerar på, i stället för utskottsnamn.

Varje ämne motsvarar ett eller flera utskott/nämnder (kolumnen `Beslut.ansvarig`).
När kommuner läggs till kan deras nämnder kopplas till samma ämnen här.
"""

AMNEN: dict[str, list[str]] = {
    "Brott och straff": ["Justitieutskottet", "Sammansatta justitie- och socialutskottet"],
    "Skola och forskning": ["Utbildningsutskottet"],
    "Vård och socialtjänst": ["Socialutskottet"],
    "Migration och socialförsäkring": ["Socialförsäkringsutskottet"],
    "Försvar och säkerhet": ["Försvarsutskottet", "Sammansatta utrikes- och försvarsutskottet"],
    "Ekonomi och budget": ["Finansutskottet"],
    "Skatter": ["Skatteutskottet"],
    "Arbetsmarknad": ["Arbetsmarknadsutskottet"],
    "Bostad och civilrätt": ["Civilutskottet"],
    "Demokrati och grundlag": ["Konstitutionsutskottet"],
    "Kultur och idrott": ["Kulturutskottet"],
    "Miljö och jordbruk": ["Miljö- och jordbruksutskottet"],
    "Näringsliv och energi": ["Näringsutskottet"],
    "Trafik och infrastruktur": ["Trafikutskottet"],
    "Utrikes": ["Utrikesutskottet"],
}

_AMNE_FOR: dict[str, str] = {u: amne for amne, utskott in AMNEN.items() for u in utskott}


def amne_for(ansvarig: str | None) -> str | None:
    """Vilket ämne ett utskott/en nämnd hör till (eller utskottets namn om okänt)."""
    if not ansvarig:
        return None
    return _AMNE_FOR.get(ansvarig, ansvarig)


def utskott_for(amnen: list[str]) -> list[str]:
    """Alla utskott som hör till de angivna ämnena."""
    return [u for a in amnen for u in AMNEN.get(a, [])]
