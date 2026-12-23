# eBadatelna (SOA Praha, střední Čechy): jen v prohlížeči

- **Podmínky archivu:** od listopadu 2026 archiv nástroj rodokmen zakazuje (`robots.txt`, HTTP 403) a omezuje automatizovaný
  provoz. Neobcházej to jiným User-Agentem, skriptem ani `fetch`. Čtení v prohlížeči tempem člověka funguje, jen stránky,
  které čteš, žádní pomocníci. Stránka s omezením, „Forbidden“ nebo nenačtený snímek = konec,
  `rodokmen brake stop ebadatelna.soapraha.cz "omezení v prohlížeči"` a dál čte uživatel.
- **Hledání:** Matriky → pole „lokalita“. Napiš obec bez posledního písmene a poslední doplň pomalu, teprve to ukáže
  našeptávač. Vyber celý název („Obec - obec X - okres Y“) a Vyhledat.
- **Popis knihy:** `https://ebadatelna.soapraha.cz/pages/MatrikaPage/matrikaId/ID` (archiválie
  `…/pages/ArchivaliePage/archivalieId/ID`). „Obecný popis matriky“ uvádí u knih po vsích rozvržení stran: řiď se jím, ne
  odhadem podle roku. Popis se ořezává asi na 250 znaků nebo chybí, úplný seznam vsí je v poli Lokality. Chybí-li
  rozvržení, sondy po deseti snímcích najdou rok za pár kroků.
- **Snímek:** `https://ebadatelna.soapraha.cz/d/ID/SNÍMEK` (archiválie `/a/…`) je zároveň trvalý odkaz. Prohlížeč načte
  celý snímek v plném rozlišení. **Ulož ho jednou a dál pracuj z disku:**
  1. `rodokmen cache find ADRESA --overview`: už ho máš? Pak prohlížeč neotevírej.
  2. Otevři adresu, počkej na načtení a spusť úryvek `ebadatelna-save` tak, aby výsledek šel do souboru
     (Playwright `browser_evaluate` s `filename: "pracovni/ebad.json"`).
  3. `rodokmen cache store pracovni/ebad.json --out vyzkum/…/x.jpg --overview`.
  Ulož každý zobrazený snímek. Claude in Chrome výsledek do souboru neuloží, tam udělá snímek obrazovky uživatel.
- Snímky z mikrofilmu bývají vybledlé: výřez s `--contrast` a poznámka v přepisu.
- Portál má krátkou denní údržbu brzy ráno a bývá nedostupný pozdě večer a v noci.
