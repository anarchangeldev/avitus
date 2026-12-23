# MZA Brno (Acta Publica, jižní Morava): snímky jen v prohlížeči

- **Podmínky archivu:** od listopadu 2026 MZA blokuje stahovací skripty a výjimky nedělá. Skriptem jen hledání knih.
  Žádné stahování, `fetch`, skládání dlaždic ani pomocníci. Správný web je jen `https://www.mza.cz/actapublica/`
  (actapublica.eu archivu nepatří).
- **Knihy obce:** `rodokmen brake curl -s "https://www.mza.cz/actapublica/matrika/hledani?typ=obec&search_by_obec=OBEC&page=1"`
  → tabulka (číslo knihy, původce, roky, počet snímků, odkaz `matrika/detail/ID`; číslo knihy ≠ ID). Výsledky jsou po
  dvaceti, projdi i další stránky. U velkých far začni samostatnými rejstříky.
- **Prohlížeč:** běžný Chrome uživatele nebo Playwright; vestavěný prohlížeč aplikace Claude dostává odmítnutí.
- Detail knihy má „Části matriky“ s rozsahy snímků. Rejstříky uvádějí stranu: přečti čísla stran na dvou snímcích a snímek
  dopočítej (`rodokmen image folio --pagina`).
- **Listuj v otevřené stránce** (`viewer.goToPage(n-1)`), návrat jde z mezipaměti. Stránku neobnovuj. Celou stránku v plném
  rozlišení nezobrazuj, stovky dlaždic naráz archiv odmítne.
- **Přiblížení:** snímek okna → rohy zápisu → úryvek `mza-zoom` → snímek prvku `.openseadragon-container` v rozlišení zařízení
  → `rodokmen image crop`.
- **Počítej jen s 10–15 snímky denně** na celou síť, i pro uživatele samotného; přiblížení se počítá. Než začneš, vyberte
  spolu, které snímky opravdu potřebujete.
- **Bílý snímek a dlaždice 403 nebo 429 = blokace**, ne pomalé načítání. Skonči, `rodokmen brake stop mza.cz "blokace snímků"`,
  pauza aspoň den, pak nejvýš jeden snímek. Jinou síť ani VPN nikdy. Dlaždice 410 blokace není, vypršel token: otevři
  adresu znovu.
- **Trvalý odkaz** je adresa `…/matrika/detail/ID?image=SOUBOR.jp2`; soubor končí číslem snímku × 10 (16 → `-00160.jp2`).
- **Sčítací operáty 1857–1921** mají vlastní portál `https://www.mza.cz/scitacioperaty/digisada/search`, stejná pravidla.
  Sada = obec a rok; snímek 1 je soupis, pak archy po domech. 1857 uvádí jen rok narození, 1869 a 1880 místo i datum;
  sloupec dat bývá psaný svisle, výřez otoč.
