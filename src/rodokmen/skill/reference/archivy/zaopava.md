# ZA Opava (digi.archives.cz: severní Morava, Slezsko, Olomoucko, Litovelsko): jen v prohlížeči

- **Podmínky archivu:** úvodní stránka badatelny uvádí, že aplikace není určena k automatizovanému prohlížení a vytěžování
  dat softwarovými nástroji. Tenhle návod to vykládá tak, že jde o hromadné a automatické procházení a stahování, ne
  o čtení jednotlivých snímků, které uživatel vede a jeho asistent v jeho vlastním prohlížeči otevírá na jeho pokyn a jeho
  tempem. Je to výklad, ne svolení archivu: řekni ho uživateli i se zněním oznámení a nech rozhodnout jeho. Když
  nesouhlasí: FamilySearch, nebo čte uživatel sám (dej mu signaturu a číslo snímku, on pošle snímek obrazovky).
- **Prohlížeč:** Claude in Chrome v uživatelově Chromu, karta v popředí, okno aspoň 1400×900. Playwright ani vestavěný
  prohlížeč aplikace ochrana nepustí. **CAPTCHU řeší uživatel, ty nikdy.** Žádný `fetch`, dávky ani pomocníci.
- **Hledání:** obec, filtr Matriky a znovu lupa. Filtr „Datum od – do“ (podle začátku svazku) vyřadí civilní matriky. Knihy
  bývají po obcích s rejstříkem na konci; druhopisy mají v signatuře „T“. Když pole Signatura vrací pořád předchozí knihu,
  napiš obec do hlavního pole nebo ji vyber v „Územní rozsah“.
- **Svazek nikdy přes `vysledekDetail/ID`** (ukáže N-tý výsledek posledního hledání), ale trvalým odkazem
  `https://digi.archives.cz/da/permalink?xid=ID` nebo klikem ve výsledcích. **Vždy ověř signaturu a název knihy.**
- **ID snímků si hned ulož**, relace po pár hodinách vyprší: entita `document.querySelector('[entityuuid]')`, snímky
  `select.getScanSelect option` („N%20uuid“). Snímek pak otevřeš kdykoli adresou
  `/da/showZoomifySeparate?imageNumberSeparate=N&myEntityUuid=ENTITA&myImageUuid=UUID`.
- **Čtení:** na té stránce přibliž zápis `Z.Viewport.zoomAndPanToView(x, y, 0.5)` (souřadnice originálu, 1 = plné rozlišení),
  počkej, odsuň myš a ulož oblast zápisu (`computer` → `zoom` se `save_to_disk`). Dál `rodokmen image crop`.
- **Celý snímek z mezipaměti prohlížeče** (na rejstřík, bez dalšího dotazu na archiv; ověřeno na macOS):
  1. `rodokmen cache find "ADRESA" --overview`: už ho máš?
  2. Otevři snímek jeho adresou a spusť úryvek `zaopava-views`, který stránku projde po pohledech.
  3. `rodokmen cache from-chrome "ADRESA" "Z.imagePath" ŠxV --out vyzkum/…/x.jpg --overview` (`--full` pro plné rozlišení,
     když jsi v kroku 2 dal `z = 1`). Chrome drží dlaždice asi 10 hodin. Chybí-li některé, krok 2 zopakuj jednou.
- Tlačítko „Uložit obrázek“ u detailu svazku nefunguje, je to chyba na straně archivu.
- **Denní limit** archiv neuvádí; ze zkušenosti asi 50 snímků, někdy jen 20–40 za pár dní. „Server Exception“ v okně snímku
  nebo „Přístup zablokován!“ = `rodokmen brake stop digi.archives.cz "denní limit"` a ten den konec. „Server Exception“ hned po
  CAPTCHA limit není: otevři úvodní stránku znovu, případně novou kartu.
- **Totéž na FamilySearch:** sbírka „Czech Republic, Church Books, 1552–1981“ a „Land Records, 1450–1889“. Svazek páruj
  přes „vol. NNNN“ = inventární číslo. Čísla snímků se liší knihu od knihy: před čtením porovnej folio, rok a dvě jména.
