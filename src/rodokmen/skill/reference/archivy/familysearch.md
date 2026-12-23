# FamilySearch (v uživatelově přihlášeném prohlížeči)

- Bez přihlášení nejde ani hledání; přihlašuje se uživatel. České matriky skoro nejsou zindexované, Slovensko ano, hlavně
  křty. Výsledek indexu je vodítko, ověř ho v matrice.
- Hodí se jako **náhrada**, když domácí archiv blokuje nebo vyžaduje jiný způsob čtení (SOA Třeboň, ZA Opava).
- Čti jen konkrétní snímky. Po sérii rychlých požadavků přijde HTTP 429 a blokace na desítky minut: `rodokmen brake stop
  familysearch.org "HTTP 429"`. Uživateli neměň otevřené karty, stránky za ochranou neobcházej.

## Slovensko („Slovakia Church and Synagogue Books 1592–1935“)
1. **Fara:** katalog `https://www.familysearch.org/search/catalog/results?q.keywords=Farský úrad OBEC` (také
   „Grécko-katolícka …“, „Evanjelická …“). Najde i fary okolí. Hledání podle místa a maďarské názvy často nenajdou nic
   nebo stejnojmennou obec v ČR.
2. **Natočené roky** ukáže tabulka filmů v záznamu (poznámka, film, DGS). Název záznamu přeceňuje: kniha „1762–1927“ může
   mít křty, sňatky a úmrtí jen do 1895. Mladší zápisy jsou ve státním archivu nebo na matričním úřadě (`../metodika.md`).
3. **Index je neúplný** a jména zkomolená, u dvou křestních jmen bývá jen jedno. Hledej přes rodiče a bez křestního jména,
   jinak listuj filmem; rejstřík „Zoznam krstov A–Z“ bývá na začátku knihy.
4. **1900–1940:** rodné listy od rodiny (uvádějí i prarodiče), náhrobky, evidence hrobů. Pravoslavní po roce 1950 mají
   starší zápisy v řeckokatolických knihách.

## Snímek do projektu
1. `rodokmen cache find ADRESA --overview`: už ho máš? (ARK je v adrese prohlížeče `/ark:/61903/3:1:…`.)
2. Playwright: úryvek `familysearch-save` s doplněným ARK, výsledek do souboru (`browser_evaluate` s `filename`).
3. `rodokmen cache store SOUBOR.json --out vyzkum/…/x.jpg --overview`.
Bez Playwrightu ať snímek stáhne uživatel tlačítkem Download. Ze Stažených přesuň **jen soubor s očekávaným názvem**.
