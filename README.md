# Politiska beslut

En sökbar databas över politiska beslut, med data som hämtas från öppna API:er.
Just nu används **Riksdagens öppna data** (betänkanden, beslutspunkter och varje
ledamots röst) och kammarens planering för **kommande beslut**. Strukturen är byggd för att fler källor, till exempel kommuner och
regioner, ska kunna läggas till som egna moduler.

## Funktioner

- Startsida med fokus på innehållet: utvalt beslut med sammanfattning och beslutspunkter, fler beslut inom dina ämnen och kommande omröstningar
- Kommande beslut (`/kommande`): betänkanden med planerat beslutsdatum, grupperade per dag, med reservationer som visar var omröstning väntas
- Ämnen med vardagliga namn ("Skola och forskning", "Brott och straff") i stället för utskottsnamn, se `amnen.py`
- Sökning i titel, sammanfattning och beteckning, med filter på flera ämnen och riksmöte
- Sortering efter datum, jämnast röstning, titel, utskott och beteckning, via meny eller klickbara kolumnrubriker
- Detaljsida med alla beslutspunkter, röstfördelning och en tabell per parti
- Konton: registrering, inloggning och utloggning (lösenorden hashas med scrypt, sessionen ligger i en signerad cookie)
- Profil med sparade inställningar: mina ämnen, "mitt parti" (visas som blå/orange tagg vid varje röstning), standardsortering och antal per sida
- Sparade beslut (★) och möjlighet att radera sitt konto
- Statistik (`/statistik`): vilka partier som röstar med regeringen, totalt och ämne för ämne, vem ett valt parti röstar med per ämne, samt det som sticker ut: när regeringen förlorade, oväntade allianser, ett parti mot alla andra, jämnaste omröstningarna, splittrade partier och tillkännagivanden. Kan filtreras på riksmöte och ämne. Regeringspartierna per period står i `REGERINGAR` i `statistik.py` och ska fyllas på när en ny regering tillträder.
- Ledamöter (`/ledamoter`, `/ledamot/{id}`): bild, parti, valkrets, närvaro, hur ledamoten röstat per ämne, alla gånger hen röstat mot sitt parti och de senaste rösterna. Sökbart och sorterbart.
- Partier (`/partier`, `/parti/{kod}`): hur partiet röstar, vilka partier det oftast röstar som, ja per ämne, när det stått ensamt eller varit splittrat, samt dess ledamöter.
- Dokument och fulltext: varje beslut har flikar för **Propositionen**, **Betänkandet**, **Debatten** och **Motioner**, med regeringens egen sammanfattning, kapitel och PDF:er.
  - Läsläge (`/dokument/{id}`): hela texten kapitel för kapitel, innehållsförteckning, sidnummer som öppnar rätt sida i PDF:en och sök i dokumentet med markerade träffar.
  - Sök (`/sok`): fulltextsökning med svensk ordlista i beslut, propositioner, betänkanden och debatter. Träffarna grupperas per beslut.
- Gratis förädling (ingen AI, inga kostnader):
  - **Riksdagens metadata:** vilket departement och statsråd som lade fram propositionen, utfallet ("Bifall till propositionen") och kammarens beslut. Regeringen (`/regeringen`) visar förslagen per departement och statsråd.
  - **Röstanalys** på statistiksidan: vilka partikonstellationer som bildar majoritet, oväntade allianser (två partier som sällan röstar lika men stod tillsammans) och tillkännagivanden till regeringen, med motionärernas partier. Beslutssidan märker tillkännagivanden och visar majoriteten vid varje omröstning.
  - **Lagar** (`/lagar`): alla helt nya lagar per månad, med när de börjar gälla, Lagrådets bedömning och EU-koppling. Kan filtreras på ämne.
  - **Lagar som berörs** (på beslutssidan och `/lag/{sfs}`): vilka lagar varje beslut inför, ändrar eller upphäver, ur rubrikerna på propositionens lagförslag. En sida per lag med alla beslut som rör den och länk till lagen.nu.
  - **Lagrådet:** vad Lagrådet tyckte och om regeringen följde det, ordagrant ur propositionens avsnitt "Lagrådet".
  - **EU-rätt:** om beslutet genomför EU-rätt enligt propositionens egen sammanfattning, och vilka EU-rättsakter propositionen hänvisar till, med länk till EUR-Lex.
  - **Fakta ur dokumenten** (`regelfakta.py`): när beslutet börjar gälla, meningar med belopp ur konsekvensavsnittet och remissinstansernas synpunkter, allt ordagrant med länk till avsnittet. Datum som bara utredningen eller remissinstanserna nämner räknas inte, och "den dag som regeringen bestämmer" visas som det. Används på beslutssidan och i `/kommande?vy=ikraft`.
- AI-förädling (kräver `ANTHROPIC_API_KEY`, ersätter de regelbaserade fakta där den finns): för varje beslut plockas fakta ut ur propositionen och betänkandet:
  - **teman** som är mer specifika än politikområdena (`/teman`, `/tema/{slug}`)
  - **när beslutet börjar gälla** (`/kommande?vy=ikraft`)
  - **ekonomiska konsekvenser** med belopp
  - **remissinstanser** för och emot
  - **berörda grupper**

  Varje uppgift länkar till avsnittet i propositionen den kommer från och märks som AI-utdragen.
- Budget (`/budget`): ekonomi och nyckeltal för alla kommuner och regioner från **Kolada**, och statsbudgeten per utgiftsområde. Se avsnittet Budget nedan.
- JSON-API: `/api/beslut`, `/api/beslut/{id}` och `/api/kommande`

## Kom igång

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m beslutsdata import riksdagen --rm 2025/26 --max 50   # hämta beslut
python -m beslutsdata uppdatera                                # nya beslut + uppdatera kommande
python -m beslutsdata serve                                    # http://127.0.0.1:8000
```

Fler kommandon:

```bash
python -m beslutsdata kallor                                   # lista datakällor
python -m beslutsdata fakta --alla                              # räkna om regelbaserade fakta
python -m beslutsdata import riksdagen --fran 2026-01-01        # allt sedan ett datum
pytest                                                          # kör testerna (offline)
TEST_DATABASE_URL=postgresql://... pytest                       # mot PostgreSQL
```

Importen kan köras om hur många gånger som helst. Befintliga beslut uppdateras
och dubbletter skapas inte. Den passar därför att köra varje natt med cron.

## Publicera på Render (gratis)

Repot innehåller `render.yaml`, som skapar en PostgreSQL-databas och webbplatsen.

1. Logga in på [render.com](https://render.com) med ditt GitHub-konto.
2. Välj **New → Blueprint** och välj det här repot. Godkänn.
3. Vänta tills bygget är klart, ungefär 2–3 minuter. Sajten får en adress som `https://beslutat.onrender.com`.

Webbtjänsten hämtar beslut själv (`AUTO_UPPDATERA=1`):
- Första gången hämtas ett års beslut, vilket tar några minuter. Sajten fungerar under tiden.
- Sedan hämtas nytt var sjätte timme.

Begränsningar på gratisplanen:
- Sajten somnar efter 15 minuter utan besök, och första sidvisningen efter det tar ungefär 30 sekunder.
- Gratisdatabasen raderas efter 30 dagar om den inte uppgraderas.

## Konfiguration

| Miljövariabel  | Standard              | Beskrivning |
|----------------|-----------------------|-------------|
| `DATABASE_URL` | `sqlite:///beslut.db` | Till exempel `postgresql+psycopg://user:pass@host/db` (kräver `pip install psycopg`) |
| `SECRET_KEY`   | genereras till `.secret_key` | Nyckel som signerar inloggningscookies. **Sätt den i produktion.** |
| `HTTPS_ONLY`   | –                     | `1` = inloggningscookien skickas bara över HTTPS |
| `AUTO_UPPDATERA` | –                   | `1` = webbtjänsten hämtar beslut vid start och var 6:e timme |
| `PORT`         | `8000`                | Port för `serve` (sätts automatiskt av Render) |

## Struktur

```
beslutsdata/
  models.py          Databasmodell (källoberoende) + användare
  importer.py        Sparar normaliserad data i databasen
  amnen.py           Ämnen -> utskott
  uppdatering.py     Hämtar nytt och uppdaterar ej fattade beslut
  statistik.py       Beräkningar för statistik- och partisidorna
  ledamoter.py       Beräkningar per ledamot
  dokumenttext.py    Gör om Riksdagens dokument-HTML till avsnitt (både PDF-omvandlad och strukturerad)
  sok.py             Fulltextsökning och markering av träffar
  regelfakta.py      Ikraftträdande, belopp, remissinstanser, lagar, Lagrådet och EU-rätt med fasta regler
  analys.py          AI-förädling: teman och fakta ur propositionerna
  kallor/
    base.py          Gränssnitt + dataklasser som alla källor översätter till
    riksdagen.py     Riksdagens API
  web/app.py         Webbplats + JSON-API (FastAPI)
  web/templates/     HTML-mallar
tests/               Tester med sparade API-svar (kräver inget nätverk)
```

Datamodell:

```
Organ ──< Beslut ──< Beslutspunkt ──< Votering ──< Rost >── Person
Anvandare ──< SparatBeslut >── Beslut
```

## Lägga till en ny datakälla (t.ex. en kommun)

1. Skapa `beslutsdata/kallor/min_kommun.py`:

   ```python
   from .base import BeslutData, Kalla, OrganInfo, PunktData, registrera

   @registrera
   class Stockholm(Kalla):
       kod = "stockholm"
       organ = OrganInfo(kod="kommun:0180", namn="Stockholms kommunfullmäktige", typ="kommun")

       def hamta(self, **alternativ):
           for arende in ...:  # anropa kommunens API
               yield BeslutData(
                   extern_id=arende["id"],
                   typ="protokollsparagraf",
                   titel=arende["rubrik"],
                   beslutsdatum=...,
                   ansvarig="Kommunfullmäktige",
                   punkter=[PunktData(nummer="1", rubrik=None, forslag=arende["beslut"])],
               )
   ```

2. Lägg till `from . import min_kommun` i `kallor/__init__.py`.
3. Kör `python -m beslutsdata import stockholm`.

Om källan bara har totalsiffror för en omröstning, och inte enskilda röster, sätter
du `ja`, `nej`, `avstar` och `franvarande` direkt på `VoteringData`.

## Fulltext och lagring

Texten hämtas en gång per dokument och sparas i tabellerna `dokument` och
`textavsnitt`. I PostgreSQL skapas GIN-index för svensk fulltextsökning
automatiskt. En stor proposition kan innehålla 1–2,5 miljoner tecken, så räkna
med ungefär 200–400 MB per riksmöte inklusive index. Renders gratisdatabas
(1 GB) räcker därför bara en kortare tid. Uppgradera databasen om fler riksmöten
ska ligga kvar.

Beslut som importerades innan dokumenten fanns får sina dokument successivt,
40 beslut per uppdatering.

## Budget

Sidan `/budget` visar ekonomi och nyckeltal för stat, regioner och kommuner.

- **Kommuner** och **Regioner** (`/budget#kommuner`, `/budget#regioner`): en tabell med alla kommuner eller regioner och en rad för Riket. Man kan välja år och se förändringen mot året innan, sortera, filtrera på namn och lägga till vilka som helst av Koladas mer än 5 000 nyckeltal. Upp till 5 rader kan jämföras sida vid sida.
- **Profil** för varje kommun och region (`/budget#enhet-0180` för Stockholm), med senaste värde, förändring, Riket och en trendlinje.
- **Staten** (`/budget#staten`): statsbudgeten per utgiftsområde, läst från `beslutsdata/budget/statsbudget.csv`.

Siffrorna för kommuner och regioner hämtas från [Koladas öppna API](https://api.kolada.se/v3) (ingen nyckel krävs) och cachas i en egen SQLite-fil (`KOLADA_CACHE`, standard i systemets temp-mapp): nyckeltalskatalogen i 7 dagar och siffrorna i ett dygn. Cachen ligger inte i sajtens databas. Den byggs upp igen om den försvinner, till exempel vid omstart på Render.

Statsbudgeten fylls i manuellt, en rad per utgiftsområde, år och typ (semikolon eller komma som avgränsare):

```
ar;utgiftsomrade_nr;utgiftsomrade;typ;belopp_mkr;kalla
2026;1;<namn på utgiftsområdet>;budget;<miljoner kr>;Budgetpropositionen 2026
```

`typ` är `budget` eller `utfall`. `belopp_mkr` får skrivas med svenskt format, till exempel `12 345,6`.

Vilka nyckeltal som visas som standard styrs i `beslutsdata/budget/kpis.py` (`default: True`).

```
beslutsdata/budget/
  api.py             /api/budget/units, /curated, /kpis, /data, /unit/{id}, /statsbudget
  kolada.py          Klient mot Kolada med cache
  kpis.py            Utvalda nyckeltal för kommuner (K) och regioner (L)
  statsbudget.py     Läser statsbudget.csv
beslutsdata/web/templates/budget.html
beslutsdata/web/static/budget.js, budget.css
```

## Gratis förädling

Bakgrundsjobbet hämtar successivt om äldre beslut som saknar utfall och departement (40 per
körning) och räknar fram regelbaserade fakta för beslut som saknar dem. Inget av det kostar
något. Höj `VERSION` i `regelfakta.py` när reglerna ändras, så räknas alla beslut om.

## AI-förädling

`beslutsdata/analys.py` skickar ett urval av texten till Claude API och får tillbaka
strukturerad JSON:
- beslutets och dokumentens sammanfattningar
- avsnitt om ikraftträdande och konsekvenser
- remissinstansernas synpunkter

Hela propositionen skickas inte.

- Aktiveras när `ANTHROPIC_API_KEY` finns. Bakgrundsjobbet analyserar då högst
  `ANALYS_PER_KORNING` (standard 15) nya beslut per uppdatering.
- Manuellt: `python -m beslutsdata analysera --max 10` eller `--beteckning 2025/26:UbU30`. `--om` kör om.
- Modell: `ANALYS_MODELL` (standard `claude-opus-5-5`). `claude-sonnet-5-5` kostar ungefär hälften.
- Kostnad: ungefär 0,15–0,25 USD per beslut med Opus, beroende på hur stora avsnitten är.
- Höj `VERSION` i `analys.py` när prompten ändras, så analyseras alla beslut om.

## Inför produktion

- Använd PostgreSQL:s fulltextsökning (`tsvector`, svensk ordlista) i stället för `ILIKE`
- Lägg till CSRF-tokens i formulären
- Begränsa antalet inloggningsförsök (rate limiting)
- Lägg till databasmigreringar med Alembic innan schemat ändras
