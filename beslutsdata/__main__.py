"""Kommandorad.

    python -m beslutsdata initdb
    python -m beslutsdata kallor
    python -m beslutsdata import riksdagen --rm 2025/26 --max 20
    python -m beslutsdata nyheter
    python -m beslutsdata uppdatera --dagar 30
    python -m beslutsdata serve
"""
import argparse
import logging


def main() -> None:
    p = argparse.ArgumentParser(prog="beslutsdata")
    sub = p.add_subparsers(dest="kommando", required=True)

    sub.add_parser("initdb", help="Skapa databastabeller")
    sub.add_parser("kallor", help="Lista tillgängliga datakällor")

    imp = sub.add_parser("import", help="Hämta data från en källa")
    imp.add_argument("kalla", help="t.ex. riksdagen")
    imp.add_argument("--rm", help="Riksmöte, t.ex. 2025/26")
    imp.add_argument("--fran", help="Från datum ÅÅÅÅ-MM-DD")
    imp.add_argument("--tom", help="Till och med datum ÅÅÅÅ-MM-DD")
    imp.add_argument("--max", type=int, dest="max_antal", help="Max antal beslut")

    sub.add_parser("nyheter", help="Hämta nyheter och pressmeddelanden (RSS)")

    upd = sub.add_parser("uppdatera", help="Hämta nya beslut och nyheter (för schemalagd körning)")
    upd.add_argument("--dagar", type=int, default=None,
                     help="Hämta beslut från de senaste N dagarna (standard: 365 om databasen är tom, annars 30)")

    srv = sub.add_parser("serve", help="Starta webbplatsen")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=int(__import__("os").environ.get("PORT", 8000)))

    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from .db import SessionLocal, init_db
    from .kallor import KALLOR

    if args.kommando == "initdb":
        init_db()
        print("Databasen är skapad.")
    elif args.kommando == "kallor":
        for kod, cls in KALLOR.items():
            print(f"{kod:15} {cls.organ.namn}")
    elif args.kommando == "import":
        if args.kalla not in KALLOR:
            p.error(f"Okänd källa '{args.kalla}'. Finns: {', '.join(KALLOR)}")
        init_db()
        from .importer import kor_import

        with SessionLocal() as s:
            n = kor_import(
                s, KALLOR[args.kalla](),
                rm=args.rm, fran=args.fran, tom=args.tom, max_antal=args.max_antal,
            )
        print(f"Klart: {n} beslut importerade från {args.kalla}.")
    elif args.kommando == "nyheter":
        init_db()
        from .nyheter import hamta_alla

        with SessionLocal() as s:
            for kod, n in hamta_alla(s).items():
                print(f"{kod:22} {'misslyckades' if n < 0 else f'{n} nya'}")
    elif args.kommando == "uppdatera":
        from .uppdatering import uppdatera

        r = uppdatera(args.dagar)
        print(f"Beslut: {r['beslut']} importerade/uppdaterade sedan {r['fran']}.")
        for kod, antal in r["nyheter"].items():
            print(f"Nyheter {kod}: {'misslyckades' if antal < 0 else f'{antal} nya'}")
    elif args.kommando == "serve":
        import uvicorn

        init_db()
        uvicorn.run(
            "beslutsdata.web.app:app", host=args.host, port=args.port,
            proxy_headers=True, forwarded_allow_ips="*",
        )


if __name__ == "__main__":
    main()
