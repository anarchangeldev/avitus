# Který archiv a jak ho číst

Matriky jsou online podle toho, **kde předci žili** (dnešní kraje zhruba odpovídají). Co smí skript, tempo a stopky řekne
vždy `rodokmen archive list`; tady je, co aplikace neví. Weby se mění, první použití ověř.

| Oblast | Archiv | Jak | Návod |
|---|---|---|---|
| východní Čechy | SOA Zámrsk (ARON) | příkaz | `aron.md` |
| západní Čechy | SOA Plzeň (Porta fontium) | příkaz | `portafontium.md` |
| severní Čechy | SOA Litoměřice | knihu v prohlížeči, snímky příkazem | `soal.md` |
| střední Čechy | SOA Praha (eBadatelna) | jen prohlížeč | `ebadatelna.md` |
| jižní Čechy | SOA Třeboň | jen prohlížeč | `trebon.md` |
| Praha | Archiv hl. m. Prahy | jen prohlížeč | `ahmp.md` |
| jižní Morava, část Vysočiny | MZA Brno (Acta Publica) | jen prohlížeč | `mza.md` |
| severní Morava, Slezsko, Olomoucko, Litovelsko | ZA Opava | jen prohlížeč | `zaopava.md` |
| Praha 1850–1914 | Národní archiv, policejní přihlášky | příkaz | `nacr.md` |
| Rakousko, Bavorsko, část Polska | Matricula | adresy z prohlížeče, snímky příkazem | `matricula.md` |
| Polsko | Geneteka | jen prohlížeč | `geneteka.md` |
| Slovensko a náhrada za jiné archivy | FamilySearch | přihlášený prohlížeč | `familysearch.md` |
| noviny, seznamy ztrát | ANNO, Kramerius | příkaz | `anno.md`, `kramerius.md` |
| mapy a domy | Archiv ČÚZK | prohlížeč | `katastr.md` |
| 17. a 18. století, židovské matriky, hroby, DNA, nový web | – | – | `ostatni.md` |

## Prohlížeč
- Před každou stránkou, snímkem i přiblížením `rodokmen brake wait WEB`. V prohlížeči brzda jinak neplatí: tempo držíš ty.
  Stránka s náhledy celé knihy je tolik dotazů, kolik má miniatur, otevírej ji jen výjimečně.
- Snímek se nenačetl nebo stránka hlásí chybu? Podívej se do síťových požadavků. Při 403, 429 nebo 503 hned skonči:
  `rodokmen brake stop WEB "HTTP 403 v prohlížeči"`.
- Připravený kód do stránky vypíše `rodokmen --text archive snippet NÁZEV` (jména ukáže `rodokmen archive snippet --help`).
  Souřadnice nebo čísla snímků na začátku přepiš. Úryvek tvaru `async () => {…}` je pro Playwright (`browser_evaluate`);
  v Claude in Chrome ho zavolej jako `await (KÓD)()`, jinak vrátí jen `{}`.
- **Claude in Chrome zahodí výstup** s adresou s parametry nebo s dlouhým hexem („BLOCKED“). Vracej jen `pathname`
  a hodnoty zvlášť, pomlčky v UUID nahraď mezerami. Výstup se ořízne asi na 1000 znaků, dlouhé seznamy vypisuj po částech.
- Snímek obrazovky má v Claude in Chrome jiné měřítko než CSS px: souřadnice násob `innerWidth / šířka snímku`.
- Bez prohlížeče pro Clauda otevře snímek uživatel, přiblíží zápis a pošle snímek obrazovky.

## Ze snímku do dat
Snímek ulož do `vyzkum/…`, pak `rodokmen media add`, `rodokmen image crop … --from …` a nález. Do `url` zápisu patří trvalý
odkaz na snímek, který jsi opravdu četl.
