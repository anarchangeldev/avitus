# Cizí stromy, GEDCOM a MyHeritage

Cizí strom je **vodítko, nikdy doklad**. Datum a číslo domu tě dovedou na stránku matriky, ale jména vždy ověř v zápisu.
Strom, který vede rodina sama, má jistotu `family`, stromy z internetu `foreign_tree`.

## Vlastní strom do prázdného rodokmenu
Uživatel si strom vedl sám (MyHeritage, Gramps…) a v rodokmenu ještě nikdo není: `rodokmen import gedcom dokumenty/strom.ged
--own "Jméno Příjmení rok"` založí všechny osoby i s údaji (`family`) a hlavní osobou je ten, koho napíšeš. `compare` ani
`adopt` pak netřeba. Když jich jménu odpovídá víc, příkaz je vypíše a nic nezapíše. Potom doklady hledej v matrikách.

## Projekt původního skillu
Má-li uživatel projekt skillu Jindřicha Šaršona (`data/osoby.py`), založ vedle nový rodokmen a v něm
`rodokmen import skill SLOŽKA`; starý se nemění. Výpis s uživatelem projdi: `moved` musí sedět, `lost` vyřeš. Údaje, které
neprokazuje přiřazený zápis, jsou `probable`, i když byla osoba `doc`; doklady k nim přidávej ze zápisů, které u ní jsou.

## Import
1. Soubor dej do `dokumenty/`. `rodokmen import gedcom dokumenty/strom.ged --title "…"`, nebo ze zálohy Family Tree Builderu
   (rozbalený ZIP) `rodokmen import ftb dokumenty/zaloha/strom.ftb --photos dokumenty/zaloha/Photos`. Vede-li strom někdo
   z rodiny, přidej `--held-by os-…`. Zálohu s fotkami dej do `.gitignore`, bývá velká.
2. `rodokmen compare zd-…` navrhne, kdo je kdo. Návrhy projdi: `rodokmen identify zt-… --accept --reason "…"` nebo `--reject`.
   Pak `compare` znovu, přijatí příbuzní pomůžou najít další.
3. `rodokmen adopt --source zd-… --all` převezme údaje. Doložené nepřebije, jde opakovat.
4. Tentýž strom podruhé vždy se `--source zd-…`, jinak vznikne jako druhý pramen.

Pasti: strom z Brother's Keeper mívá místa v 6. pádě („Táboře“). Kořenem často není uživatel. „Smart Match“ bývá jiný pár ze
stejného domu. Poznámky a připojené skeny (opisy matrik, parte, domovské listy) přečti celé, bývají nejcennější.

## Export
Před exportem `rodokmen check`. **Vždy se zeptej, kam soubor půjde a jestli má obsahovat i žijící.** Výchozí je ne: jsou jen
„Žijící osoba“ nebo „Chráněná osoba“. `--living` jen na výslovné ano a s připomenutím, že údaje dostane i cílová služba.
- **Gramps a jiné programy:** `rodokmen export gedcom` → `pracovni/rodokmen.zip`. Rozbal ho a importuj `.ged`.
- **MyHeritage s obrázky** jde jen přes Family Tree Builder (zdarma): `rodokmen export gedcom --target ftb --house-in-place`.
  Složku nepřesouvej. Ve FTB: File → Import GEDCOM → restart (obrázky se ukážou až potom) → kontrola → Sync. Web MyHeritage
  přijme jen `.ged` bez obrázků a založí nový samostatný strom.
- Jen předci jedné osoby `--root os-…`, bez obrázků `--no-media`.
Souhrn exportu (chránění, vynechané, varování) projdi s uživatelem dřív, než soubor nahraje. Nahrává on.

## Doplnění vlastního stromu na MyHeritage
Celý export by vytvořil duplicity, proto jen rozdíl:
1. Uživatel ve FTB: Sync, pak export GEDCOM. Importuj ho se `--source zd-…`, `compare`, rozhodnout návrhy, `adopt`.
2. `rodokmen export gedcom --diff zd-… --target ftb --house-in-place` → nové osoby a kotvy, ke kterým se připojí, a vedle
   přehled změn. Projdi ho s uživatelem, hlavně POZOR (strom na tom místě už někoho má) a rozpory.
3. Uživatel ve FTB: záloha, Import GEDCOM → Merge into project, restart. Kotvy spojí ručně podle dvojic v přehledu; Kontrola
   duplicit se sníženou citlivostí jich většinu najde. FTB sám nic nespojí. Pak Sync.
4. Nový export z FTB znovu naimportuj se `--source zd-…`, jinak by se příště nové osoby tvářily jako chybějící.
