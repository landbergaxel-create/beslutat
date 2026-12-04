"""Utvalda nyckeltal från Kolada som visas som standard på Budget-sidan.

`short` är en kort kolumnrubrik. `default` styr vilka som visas som kolumner
direkt i tabellen; resten visas på enhetens profilsida och kan läggas till.
Alla andra av Koladas 5 000+ nyckeltal kan läggas till via sökningen.
"""

CURATED = {
    # Kommuner (municipality_type K, eller A = gäller båda)
    "K": [
        {"id": "N01951", "short": "Invånare", "default": True},
        {"id": "N00901", "short": "Skattesats", "default": True},
        {"id": "N03007", "short": "Årets resultat, kr/inv", "default": True},
        {"id": "N03102", "short": "Resultat, % av skatt", "default": True},
        {"id": "N03106", "short": "Soliditet", "default": True},
        {"id": "N03010", "short": "Skatteintäkter, kr/inv"},
        {"id": "N03067", "short": "Nettokostnad, kr/inv"},
        {"id": "N03132", "short": "Nettoinvesteringar, kr/inv"},
        {"id": "N00097", "short": "Nettokostnadsavvikelse"},
        {"id": "N20044", "short": "Äldreomsorg, kr/inv"},
        {"id": "N03002", "short": "Soliditet inkl. pensioner"},
        {"id": "N03079", "short": "Nettokostnad, % av skatt"},
        {"id": "N03103", "short": "Självfinansiering invest."},
    ],
    # Regioner (municipality_type L)
    "L": [
        {"id": "N01951", "short": "Invånare", "default": True},
        {"id": "N60918", "short": "Skattesats", "default": True},
        {"id": "N63019", "short": "Årets resultat, kr/inv", "default": True},
        {"id": "N63016", "short": "Resultat, % av skatt", "default": True},
        {"id": "N63007", "short": "Soliditet", "default": True},
        {"id": "N63010", "short": "Skatteintäkter, kr/inv"},
        {"id": "N63009", "short": "Nettokostnad, % av skatt"},
        {"id": "N63001", "short": "Finansnetto, % av skatt"},
        {"id": "N63008", "short": "Soliditet koncern"},
    ],
}
