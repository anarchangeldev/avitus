# Příkazy a chování aplikace

Podrobný popis pro toho, kdo chce vědět, co který příkaz přesně dělá. Úvod je v [README](../README.md).

## Úložiště

Každá entita je jeden soubor JSON v `data/<druh>/<klíč>.json` (např. `data/person/os-0001.json`); adresář určuje
typ. Seznamy (přesměrování ID, staré adresy) jsou soubory vedle, deník je v `log/<datum>.jsonl`.

- **index** — `.rodokmen/index.sqlite` je jen mezipaměť; kdykoli se dá smazat a znovu postavit ze souborů.
- **zápisy s žurnálem** — zápis prochází žurnálem, takže přerušený (pád, Ctrl-C) se při dalším příkazu dokončí
  a databáze je celá v novém stavu, nebo beze stop ve starém.
- **ID** — přidělují se bezpečně i z několika git worktree najednou; dvě souběžné práce nikdy nedostanou stejné ID.
- **`data_format`** — verze formátu dat v `rodokmen.toml`; aplikace s jiným formátem odmítne zapisovat.
- **integrita** — každý zápis kontroluje pravidla nad celou databází a odmítne to, co přidá porušení.

Aplikace data nikdy necommituje do gitu; git jen čte a instaluje hooky.

## Příkazy

- `rodokmen check --integrity` — zkontroluje pravidla integrity; s nálezem končí kódem 3.
- `rodokmen hooks install` — nainstaluje git hooky (`post-merge`, `post-rewrite`), které po merge kontrolu pustí.
  Projekt smí být i v podsložce repozitáře; hook jednoho projektu jiný projekt téhož repozitáře nepřepíše.
- `rodokmen renumber ID` — nové ID, když dva klony (cloud, jiný počítač) založily stejné a hrozí add/add konflikt.
  Pusť na své větvi **před sloučením** (napřed `git fetch`, ať nové ID nekoliduje ani s druhou stranou): tam každý
  odkaz na ID patří tvé entitě. Přepíše odkazy i značky, zapíše přesměrování a vypíše, co změnil; pak commit a merge.
  Rozdělané sloučení (`git_in_progress`) i už sloučený konflikt (`already_merged`) odmítne — nešlo by poznat, čí
  odkaz je čí. Deník, zveřejněná vydání webu a `rodokmen.toml` nepřepisuje.
- `rodokmen migrate` — převede data na `data_format` této aplikace; aktuální data nechá být.
- `rodokmen archive list|search|volume|image|fetch|link|batch|snippet` — portály archivů: hledání svazků, popis, snímky, odkazy
  a úryvky JavaScriptu do prohlížeče. Weby, které skripty nepovolují, odmítne (`browser_only`) bez dotazu a řekne
  postup. `image` snímek zmenší na polovinu, plné rozlišení je `--level 0`.
- `rodokmen gaps [OSOBA]` — co na linii předků chybí: články mezi generacemi, které nejsou doložené, a kolik předků na
  nich visí; zápisy bez přepisu; události bez dokladu s rozmezím let, od nejsnazší: kniha už je v databázi, je potřeba ji
  najít, známé knihy už někdo prošel, chybí obec nebo příjmení, možná ještě na matričním úřadě.
- `rodokmen godparents` — kmotři a svědci, kteří se vracejí nebo nesou příjmení rodiny.
- `rodokmen parents OSOBA [--also OSOBA]` — možní rodiče vedle sebe: co mluví pro, co proti, která námitka padla, jak
  důkladně se u nich hledal křest, a úvahy o nich. `--also` posoudí i někoho bez vazby. Nic nevybírá ani nezapisuje.
- `rodokmen absent OSOBA` — co dokazuje, že se narození, sňatek nebo úmrtí nenašlo: po obcích roky přečtené s doklady, jen
  v rejstříku, orientačně a vůbec, k tomu nepřečtené okolní obce a podoby příjmení, které hledání nejmenují.
  Přečtené roky, u kterých hledání neuvádí příjmení (`target.surnames`), nepočítá, ale vypíše, koho tam kdo hledal.
- `rodokmen around OSOBA` — kdo se kolem osoby vrací: kmotři, svědci a sousedé z jejích domů; `**` značí toho, kdo je
  v zápisech rodiny i v jejím domě.
- `rodokmen house [OBEC] [ČÍSLO]` — kdo se v zápisech objevil pod stejným číslem domu a kdy; bez obce a čísla
  domy s více zápisy, `--surname RODU` jen domy, kde byl ten rod. Matrika často píše jen číslo bez obce: řádek pak říká, že obec je
  z poznámky nebo jen odvozená, a `--unsure` vypíše, co ověřit.
- `rodokmen rereads` — zápisy, které stojí za druhé čtení ze snímku na disku, bez archivu: napřed osoby, jejichž
  příjmení je čteno různě, pak předci a nejistá místa.
- `rodokmen coverage [OBEC] [--surname RODU]` — mapa knih po obcích, zvlášť narození, sňatky a úmrtí: které roky kryjí
  matriky v databázi, co je přečtené, co jen zběžně a co ještě ne. Kniha potřebuje `places`, `covers` a `contains`.
  Má-li obec v knize jiné roky, patří do `place_periods`; platí-li jen pro křty, svatby nebo úmrtí, i s `kinds`
  (třeba `["birth"]`). Druh, který u obce v `kinds` chybí, pak v knize pro ni není.
- `rodokmen families [SOUBOR|-]` — děti vypsané z rejstříku křtů (`date`, `given`, podle možnosti `father`, `mother`, `house`,
  `note`) rozdělí do pravděpodobných rodin a řekne, co ověřit. Je to příprava, ne doklad: nic nezapisuje.
- `rodokmen person merge PONECHAT ODSTRANIT` — dvě osoby, které jsou jeden člověk, spojí: fakta, zápisy, příbuzní i snímky
  jsou pak u jedné a staré ID na ni vede. Vypíše tvrzení, která říkají totéž (`fact merge`), a údaje s víc hodnotami
  (`prefer`). Odmítne, co jeden člověk být nemůže: rodiče a dítě, partnery, dva lidi z jednoho zápisu, dva různé
  doložené dny narození. Přijaté ztotožnění má přednost před navrženým. Je-li táž persona u jedné přijatá a u druhé
  zamítnutá, platí zamítnutí, že jsou to dva lidé: odmítne a řekne, čím ho s novým důvodem vrátit na návrh.
- `rodokmen person split OSOBA ZÁPISY... --reason "…"` — opak: v jedné osobě jsou dva lidé. Vybrané persony (`vy-…`) nebo
  zápisy (`ci-…`) dostane nová osoba a s nimi tvrzení a příbuzné, které na nich stojí. Co dokládají zápisy obou, mají
  obě, každá se svým dokladem. Důvod se zapíše jako odmítnuté ztotožnění. Vypíše, co má kdo ještě rozhodnout a které
  texty osobu zmiňují.
- `rodokmen record ask ci-… [--language němčina]` — text žádosti o přečtení na genealogické fórum: předmět, kniha, odkaz,
  vlastní pokus a nejistá místa. Nic neposílá a zápis, ve kterém může být někdo živý, odmítne.
- `rodokmen report OSOBA|HLEDÁNÍ [--branch] [--out zprava.md|zprava.html]` — zpráva o výzkumu: zadání, co je zjištěné
  a z čeho, jak se k tomu došlo, rozpory, co se prošlo i bez výsledku, co zbývá a očíslované prameny. `--branch` přidá
  všechny předky. O lidech, kteří mohou žít, nic neříká a texty, které o nich mluví, vynechá a spočítá (`--living` ne).
- `rodokmen surname similar [pj-…]` — příjmení, která mohou být jeden rod psaný dvěma způsoby: liší se jen pravopisem,
  nebo jedním písmenem a vyskytují se ve stejné obci a době. Totéž připomene `person find` a zápis nového příjmení.
  Nic nespojuje. Dvojici, která jsou dva rody, umlčí poznámka u jednoho z nich s ID druhého.
- `rodokmen surname merge PONECHAT ODSTRANIT` — totéž příjmení dvakrát, nebo založené omylem (třeba po opravě čtení):
  zbude jedno, odkazy se přepíší a staré ID na něj vede. Z podob zaniklého převezme jen ty, které má nějaký zápis.
- `rodokmen source merge PONECHAT ODSTRANIT` — tatáž kniha založená dvakrát: zápisy, pokrytí, období obcí i stopy jsou pak
  u jednoho pramene a staré ID na něj vede. Doplní, co ponechaný neuvádí, a vypíše, co druhý uváděl jinak. Liší-li se
  signatura, archiv nebo druh, odmítne. Dvojice (stejná adresa, nebo signatura v témže archivu) hlásí `check`
  (`same_source`) a hned i zápis nového pramene.
- `rodokmen place merge PONECHAT ODSTRANIT` — totéž místo dvakrát: zbude jedno se jmény, polohou a odkazy obou a staré ID
  na něj vede. Bez společného jména, nebo když se liší druh, poloha či nadřazené místo, odmítne; jinou podobu jména
  nejdřív doplň přes `rodokmen edit`.
- `rodokmen letter add "KDO" "O ČEM" [--waiting "NA CO"] [--received] [--day RRRR-MM-DD] [--for os-…]`, `letter list`,
  `letter done ČÍSLO "VÝSLEDEK"` — s kým se o rodokmenu píše a na co se čeká. Nic neposílá. Je jen
  v `soukrome/korespondence.json`; když by ho git vzal, příkaz nic nezapíše.
- `rodokmen watch add|check|remove` — hlídač nově zveřejněných knih: zopakuje uložená hledání (`hlidane.json`) a řekne, co přibylo.
- `rodokmen reading add|show|export` — přepisy a překlady snímků v `prepisy/`. `archive image` u celého přečteného
  snímku vrátí přepis místo obrázku (`--fresh` dá obrázek). Export vynechá zápisy mladší než 110 let.
- `rodokmen brake status|stop|unblock|wait|curl|bash|run|guard` — brzda proti zablokování archivem, viz níže.
- `rodokmen cache status|find|store|from-chrome` — mezipaměť snímků společná pro všechny projekty na počítači; uloží
  i snímek z prohlížeče, u webů bez skriptů.
- `rodokmen image crop|frame|verify|book-map|columns|folio|overview` — výřezy, rámečky a pomůcky pro čtení, bez sítě.
  Jen `book-map` a `columns` umí místo souborů i svazek z archivu `PORTÁL SVAZEK OD DO [KROK]` (stahuje přes brzdu
  a mezipaměť): mapa nejvýš 60 snímků (krok 10), sloupce nejvýš 4 (krok 1) v plném rozlišení. `columns --columns` je
  počet stejných pruhů, nebo hranice `0.3,0.55,0.8`.
  `crop` a `frame` vypíšou koncept (`draft`) pro `rodokmen write`, samy do dat nezapisují.
- `rodokmen place geocode "Obec"` — souřadnice obce z OpenStreetMap a koncept místa; víc možností = žádný koncept.
- `rodokmen place geocode "Obec" --house 12` — poloha domu podle čísla popisného z RÚIAN (ČÚZK) a koncept místa druhu
  `building` pod obcí; `--houses` projde naráz všechny staré domy v datech, které polohu nemají. Ven jde jen jméno obce
  a čísla, obec stojí nejvýš dva dotazy a odpovědi zůstanou v `.rodokmen/`. Dům musí být v části obce toho jména
  nejvýš 3 km od jejích souřadnic; je-li číslo ve víc částech města, nevybere se nic. Fakta se nemění, web si dům najde
  podle obce a čísla. `coords.source` `ruian` znamená odhad (dnešní dům téhož čísla), `manual` dům ověřený na staré
  mapě. Domy lidí, kteří mohou žít, ani údaje od roku `privacy_born_from` se nehledají a na webu se přesně neukážou.
- `rodokmen import gedcom|ftb|skill`, `compare`, `adopt`, `export gedcom` — cizí stromy, GEDCOM a MyHeritage, viz níže.
- `rodokmen web data|build|preview|deploy|contributions` — rodinný web: kontrola, sestavení, náhled, nasazení a příspěvky, viz níže.

## Výzkum a nález

Příkazy se pouští v projektu rodokmenu (složka s `rodokmen.toml`, nebo kdekoli pod ní), aplikace nainstalovaná
podle README, nebo ze zdrojáků přes `uv run --project <složka aplikace> rodokmen …`. Výstup je jeden řádek JSON; `--text` před příkazem
(`rodokmen --text status`) dá text pro člověka. Dlouhé seznamy se krátí (`more` říká, kolik položek chybí),
`--detail` za příkazem je vypíše celé. Kód 2 = očekávaná chyba (`error`, `message`, `hint`), 3 = porušená
integrita.

- `rodokmen status` — začátek práce: počty, aktuální a otevřená hledání, stopy, kde dál, upozornění.
- `rodokmen next [--family OS]` — otevřené cesty stop: na řadě a čekající na jiné; `searches` jsou hledání cesty,
  `lead_searches` ostatní ukončená hledání její stopy. `tips` je, co se dá u předků ještě zkusit podle povolání, doby
  a země (`tips.toml`) a co nemá stopu, hledání ani žádost. Kniha celé obce (cechovní, gruntovní, kronika) je tam jednou za obec, `others` jsou
  další předci, kterých se týká; jedna stopa nebo hledání ji vyřídí pro celou obec. Čím se u role někdo začal zabývat,
  to další tip téže role nenabídne, zbytek ukáže karta osoby. `rodokmen next --take OS:TIP` z toho založí stopu.
- `rodokmen check [--rule PRAVIDLO]` — integrita a upozornění k výzkumu; upozornění návratový kód nemění. Stejná upozornění
  jsou na jednom řádku s počtem, soukromí a změněné soubory první; jednotlivě je vypíše `--rule`, úplně všechna `--detail`.
- `rodokmen person find "jméno příjmení" [--personas]` — osoby (a persony) podle jména, i přes varianty příjmení. Najde i podle části víceslovného příjmení.
- `rodokmen person show OS` — karta osoby: jména, fakta, rozpory, rodina (u dětí druh vztahu), persony, stopy, poznámky, úvahy a nejvýš tři tipy, co se dá podle povolání ještě najít.
- `rodokmen person era OS` — války, epidemie, hladomory a reformy v letech života osoby i s věkem, z vestavěného kalendáře.
- `rodokmen persona candidates VY [--propose]` — kdo by persona mohla být a jaká ztotožnění už má; `--propose` zapíše
  silné kandidáty, nebo řekne, proč nic nenavrhl (`not_proposed`).
- `rodokmen lineage [OS] [--generations N]` — předci s Kekulého čísly (bez `OS` kořen z `rodokmen.toml`).
  Preferovaného rodiče bez určeného pohlaví očíslovat neumí: vyjmenuje ho zvlášť (`unknown_sex`).
- `rodokmen ideas` — náměty na zajímavosti: dítě před svatbou nebo krátce po ní, věk a věkový rozdíl při sňatku, více
  sňatků, dlouhověkost, úmrtí po porodu a v letech epidemií, narození o Vánocích, rod v jednom domě, předek vícekrát,
  nejstarší předci, řemesla. Jen čte; dny a roky počítá jen z přesných dat (ne „asi“, „před“, dopočtená, nejistě
  čtená), vyvrácené a důvěrné údaje vynechá. Každý námět nese osoby (s označením, kdo může žít), `tv-…`/`vz-…`,
  doklady a nejslabší jistotu; před zveřejněním ho ověř v zápisu.
- `rodokmen show ID` — libovolná entita, kdo na ni odkazuje a co k jejímu druhu patří.
- `rodokmen write [SOUBOR|-]` — celý nález v jedné transakci: nové entity, úpravy, pokrytí a konec hledání.
- `rodokmen edit ID [SOUBOR|-]` — úprava jedné entity: `{"set": {…}, "append": {…}, "unset": […]}`. Stav ani dvojici
  ztotožnění (`state`, `persona`, `person`) nemění, to dělá `identify`. Z `attribution` jde nastavit jen úvaha:
  `"set": {"attribution": {"reasoning": "uv-…"}}` (`null` ji zruší).
  Kus textu vymění `"replace": {"text": [{"old": "…", "new": "…"}]}`, celé pole se neposílá. `old` musí být v poli právě
  jednou, jinak se nezapíše nic; hledá se ve všech textech pole, i v odstavcích textu webu a v částech přepisu.
  Jednu položku seznamu (třeba cestu stopy) upraví
  `"change_items": [{"field": "paths", "index": 0, "expect": {"text": "…"}, "set": {"state": "done"}, "unset": […]}]` —
  `index` od 0, `expect` je, co položka říká teď; nesedí-li, nezapíše se nic (`changed_since`). Ostatní položky
  zůstanou; přidat další do téhož seznamu (`append`) jde zároveň. `"expect_changed"` (hodnota `attribution.changed` z `show`, `"never"` = ještě neupravená) odmítne úpravu
  entity, kterou mezitím změnil někdo jiný. Obojí jde i v `updates` nálezu.
- `rodokmen identify VY OS [--propose|--reject] --reason "…"` — kdo je persona (bez volby přijme);
  `rodokmen identify ZT --accept|--reject` rozhodne o existujícím ztotožnění; `--by` tam nic nemění, autor zůstává.
  Obrácené rozhodnutí vyprázdní `reasoning` a `evidence_kind` (patřily k opaku) a řekne to. Zamítnuté jde s novým důvodem vrátit na návrh (`--propose`), přijaté ne.
- `rodokmen prefer TV|VZ` — který fakt nebo biologický rodič se ukazuje.
- `rodokmen search start "CÍL" [--person OS] [--source ZD] [--lead ST] [--replace | --beside]` — začne hledání.
- `rodokmen search cover --source ZD --thoroughness …` — připíše, co se prošlo; `--surname` řekni vždy, i když se nic nenašlo.
- `rodokmen search end VÝSLEDEK --finding "…" [--next "…"]` — ukončí hledání.
- `rodokmen search show [HL]` — hledání (bez ID aktuální).
- `rodokmen search covered --source ZD [--years OD DO] [--surname P] [--kind DRUH]` — už to někdo prošel?
- `rodokmen archive image|fetch … --out vyzkum/… [--search HL] [--found "…"]`, stejně `cache store` a `cache from-chrome` —
  snímek uložený do `vyzkum/` rovnou zapíšou, `media add` už není potřeba. Celý snímek je jen na disku (s odkazem do
  archivu, do gitu nepatří), výřez přes `--box` do gitu patří. Náhled (`--overview`, `pracovni/`) se nezapisuje.
  Připojí se k `--search`, jinak k `RODOKMEN_SEARCH`, jinak k běžícímu hledání téhle session; ke společnému
  `.rodokmen/current_search` nikdy. `archive fetch` hledání určí při spuštění. Příkaz vypíše, kam zapsal. Stejný snímek
  podruhé není chyba, přepsaný soubor upraví svůj záznam (a ztratí souhlas se zveřejněním).
- `rodokmen media add CESTA… --kind DRUH [--found "…"] [--publish] [--disk-only --origin ODKAZ] [--list SOUBOR|-]` — zapíše
  soubory z projektu, všechny, nebo žádný. Volby platí pro všechny; `--list` je JSON seznam, údaj v něm má u svého souboru
  přednost: `[{"path": "…", "kind": "crop", "origin": "…", "found": "…", "disk_only": false, "publish": true}]`.
  `--disk-only`: celý snímek, který nepůjde do gitu; nepočítá se do `media_limit_gb` a potřebuje odkaz do archivu.
  Chybějící a změněné soubory hlásí `rodokmen check` (`media_missing`, `media_changed`). Soubory v `soukrome/`,
  `data/`, `log/`, `.rodokmen/`, `rodokmen.toml` a skryté odmítne.

`write` a `edit` čtou bez souboru (nebo s `-`) standardní vstup; dvakrát uvedený klíč v jednom objektu je chyba.
Sloučené (přesměrované) ID čtecí příkazy, `identify`, `prefer` i `search …` samy převedou na dnešní (kromě `next`
a `persona candidates` to řeknou v `redirected_from`); `write` a `edit` ho odmítnou a dnešní ID napíšou.

### Aktuální hledání

`search start` zapíše hledání a uloží jeho ID mimo git jako aktuální. Každá session Claude Code má svoje
(`.rodokmen/current_search-<session>`, pozná se sama), všichni ostatní společné `.rodokmen/current_search`.
Na něj míří `search cover`, `search end`, `"search": {"search": "current", …}` v nálezu (výchozí), `media add`
i `identify`. Proměnná `RODOKMEN_SEARCH=hl-0007` soubor přebije — tak se pokračuje v hledání, které začala
jiná session. Dokud tvoje hledání běží, `search start` bez `--replace` další nezačne; druhé vedle něj založí
`--beside` a u jeho příkazů pak dávej `RODOKMEN_SEARCH=hl-…`. `search end` (i konec hledání ve `write`) ukončené
hledání zapomene všude, kde bylo aktuální.

### Příklad: nález přes `write`

Koncept entity nemá `id` ani `attribution`, doplní je aplikace (smí v něm být jen `"attribution": {"reasoning": "uv-…"}`). Místo ID smí stát lokální klíč `@jméno`
jiného konceptu — v polích i ve značkách v textu (`{@josef}`). Buď se zapíše všechno, nebo nic.
Dvojice persona–osoba, která už ztotožnění má, se v nálezu odmítne (rozhoduje `identify`), přijaté a zamítnuté
ztotožnění potřebuje `reason`. Koncept souboru (`media`) musí sedět se souborem na disku (`sha256`, `size`).

```sh
rodokmen search start "Narození Josefa Vrány kolem 1850"
rodokmen write nalez.json
```

`nalez.json`:

```json
{
  "drafts": [
    {"kind": "surname", "key": "@vrana", "data": {"name": "Vrána", "stems": ["vran"], "feminine": "Vránová"}},
    {"kind": "repository", "key": "@archiv", "data": {"kind": "archive", "name": "Zkušební archiv"}},
    {"kind": "source", "key": "@matrika", "data": {"kind": "parish_register", "title": "Matrika narozených Dolany 1", "repository": "@archiv", "quality": "original"}},
    {"kind": "record", "key": "@zapis", "data": {"source": "@matrika", "kind": "birth", "locator": {"frame": "15"}, "date": {"original": "3. 5. 1850", "start": {"year": 1850, "month": 5, "day": 3}}}},
    {"kind": "persona", "key": "@dite", "data": {"record": "@zapis", "role": "child", "information": "primary", "names": [{"original": "Josef Vrána", "given": "Josef", "surname": "Vrána", "surname_id": "@vrana"}]}},
    {"kind": "person", "key": "@josef", "data": {"sex": "M", "life": "deceased"}},
    {"kind": "identification", "data": {"persona": "@dite", "person": "@josef", "state": "accepted", "certainty": "documented", "reason": "zápis o narození této osoby"}},
    {"kind": "fact", "data": {"kind": "name", "person": "@josef", "certainty": "documented", "preferred": true, "value": {"name": {"given": "Josef", "surname": "Vrána", "surname_id": "@vrana"}}, "evidence": [{"record": "@zapis", "persona": "@dite"}]}},
    {"kind": "fact", "data": {"kind": "birth", "person": "@josef", "certainty": "documented", "preferred": true, "value": {"date": {"original": "3. 5. 1850", "start": {"year": 1850, "month": 5, "day": 3}}}, "evidence": [{"record": "@zapis", "persona": "@dite"}]}},
    {"kind": "note", "data": {"kind": "context", "text": "{@josef} je první zapsaná osoba.", "about": ["@josef"]}}
  ],
  "search": {
    "cover": [{"source": "@matrika", "frames": "10-20", "years": {"start": 1849, "end": 1851}, "target": {"surnames": ["Vrána"], "record_kinds": ["birth"]}, "thoroughness": "with_evidence"}],
    "end": {"result": "found", "finding": "Narození {@josef} na snímku 15."}
  }
}
```

Výstup (v JSON na jednom řádku); koncept bez klíče má `#<pořadí>`:

```json
{
  "created": {
    "@vrana": "pj-0001", "@archiv": "ar-0001", "@matrika": "zd-0001", "@zapis": "ci-000001",
    "@dite": "vy-000001", "@josef": "os-0001",
    "#7": "zt-0001", "#8": "tv-000001", "#9": "tv-000002", "#10": "po-0001"
  },
  "updated": [],
  "search": "hl-0001",
  "written": 11,
  "note": null
}
```

Neprázdné `note` znamená, že data jsou zapsaná, ale něco po zápisu selhalo — nález znovu neposílej.

## Cizí strom, GEDCOM a MyHeritage

Cizí strom je stopa, nikdy doklad: co z něj přijde, má jistotu `family` nebo `foreign_tree` a doložené nepřebije.
Kontakty (e-mail, telefon, adresa) se neimportují ani neexportují.

**Údaje žijících ven jen na výslovné přání toho, komu rodokmen patří.** Bez něj `--living` nikdy nepřidávej, ani když by se hodil;
o žijících a nedávno zemřelých je pak v souboru jen „Žijící osoba“ / „Chráněná osoba“.

- `rodokmen import gedcom SOUBOR.ged [--media SLOŽKA]` — strom jako pramen `zd-…`: zápisy a persony, osoby a
  fakta zakládá jen `--own`; o žijících jen jméno a rok. U sňatku i věk obou, svědci a kmotři do poznámky (žijící
  bez jména), obrázky rodiny jen když v ní nikdo nežije. Soubor i složka leží uvnitř projektu.
- `rodokmen import ftb ZÁLOHA.ftb [--photos SLOŽKA]` — totéž ze zálohy Family Tree Builderu (rozbalený ZIP).
- **volby importu** — `--title`, `--author` a `--held-by OS` (kdo z rodiny strom vede) popíšou nový pramen.
  Tentýž strom podruhé vždy se `--source ZD`, jinak vznikne jako druhý pramen; opakovaný import mění jen to, co se
  změnilo, a zmizelé osoby jen označí. `--force` pustí i neúplný soubor nebo strom, který nevypadá jako ten uložený;
  použij ho, jen když víš, proč ho import odmítl.
- `--own "JMÉNO ROK"` (u obou importů) — vlastní strom do rodokmenu, kde ještě nikdo není: založí všechny osoby, převezme
  jejich údaje, rodiče a páry s jistotou `family` a z toho, koho napíšeš, udělá hlavní osobu. Jméno stačí bez diakritiky,
  rok narození rozliší jmenovce, místo jména jde i číslo ze stromu (`@I1@`). Dokud není jasné, kdo to je, nezapíše se nic.
  Strom naimportovaný dřív bez téhle volby: totéž se `--source ZD`. Další verze stromu už bez `--own`, přes `compare`.
  U žijících převezme jen jméno a rok narození.
- `rodokmen import skill SLOŽKA` — celý projekt původního skillu do prázdného rodokmenu: osoby, zápisy s výřezy a přepisy,
  deník, otázky, příběhy, mapa. Starou složku jen čte, kopie souborů dá do `dokumenty/stary-projekt/` a vypíše, kolik čeho
  bylo a kolik je (`moved`), co není jako dřív (`lost`) a co zůstalo (`left`). Postup: [prechod-ze-skillu.md](prechod-ze-skillu.md).
- `rodokmen compare ZD [--margin N]` — navrhne, kdo ze stromu je kdo u nás. Návrhy projdi a rozhodni
  (`rodokmen identify ZT --accept|--reject --reason "…"`), pak ho pusť znovu: přijatí příbuzní pomůžou najít další.
- `rodokmen adopt ZT` nebo `rodokmen adopt --source ZD --all` — z přijatých ztotožnění převezme údaje a vztahy; co už
  máme, dostane strom jen jako další doklad. Jde opakovat, nic nezdvojí. Z osoby, která může žít, jen jméno.
- `rodokmen export gedcom` — rodokmen i s obrázky do `pracovni/rodokmen.zip` (GEDCOM 5.5.1, `--version 7`). Jen text:
  `--no-media` nebo `--out soubor.ged`. Jen předci jedné osoby: `--root OS`. Obrázky jsou výřezy zápisů, fotky
  a dokumenty; snímky celých stránek přidá `--with-scans`. Předchozí export přepíše jen `--overwrite`.
  Kopie obrázků jdou ven bez metadat (poloha, komentáře, náhled) a správně otočené, originály se nemění. Co vyčistit
  neumím (HEIC, víc snímků, PDF s autorem, názvem, předmětem nebo klíčovými slovy), vynechám a napíšu to.
  Fakty, soubory a poznámky označené jako důvěrné nebo soukromé (`restriction`) zůstanou doma
  i s tím, co by je prozradilo; vyveze je jen `--with-restricted`. Zamčené (`locked`) se vyvezou, jen se značkou.
- `rodokmen export gedcom --target ftb` — složka `pracovni/rodokmen/` pro Family Tree Builder, jediná cesta na
  MyHeritage i s obrázky. Před importem ji nepřesouvej.
  Hlavní fotkou osoby je její první snímek druhu `portrait`, na popisku nezáleží (druh změní `rodokmen edit so-…`).
- `rodokmen export gedcom --diff ZD` — jen co importovaný strom nemá: nové osoby a kotvy, ke kterým se připojí. Vedle
  je přehled `rozdil_zmeny.md` s postupem a dvojicemi ke spojení; nejdřív vyřeš, co je v něm pod POZOR a Zkontroluj.
  `--with-changed` přidá i osoby ze stromu, u kterých máme něco nového. Co je nové: u stromu
  s jedinou importovanou verzí všechno doložené mimo něj, potom co je novější než import poslední verze (tentýž
  soubor znovu se nepočítá); `--changed-since RRRR-MM-DD` určí den.

Celý postup: `import` → `compare` a rozhodnout návrhy (opakovat, dokud něco navrhuje) → `adopt` → `export --diff` →
sloučit v programu → strom znovu vyvézt a naimportovat se `--source`.

## Rodinný web

Web má dvě vydání: `prehled` (bez žijících, výzkumu a obrázků) a `vse`. Obě se skládají z databáze; co je v nich
jen pro jednoho člověka, leží vedle ve složce `osobni/`.

Stránka Lidé má čtyři pohledy: strom, řeku, vějíř a seznam. **Řeka** ukazuje všechny najednou na časové ose; kde kdo
stojí, se spočítá při sestavení (`webapp/src/lib/river.ts`, asi pět vteřin na vydání). Výška žijících vychází jen
z generace, jejich datum se nečte.

- `rodokmen web data` — složí data a vypíše nálezy, bez Node. Nález = kód 3 a web nejde vydat; `review` je jen
  k přečtení. Vypíše se začátek seznamů, `--detail` vše.
- `rodokmen web build` — sestaví obě vydání do `.rodokmen/web/releases/<čas>/`, zkontroluje hotové soubory a teprve
  pak vydání zařadí; s nálezem nevznikne nic. Drží se tři poslední. Potřebuje Node 22.18 nebo novější a při prvním
  běhu internet (`npm ci`).
- Stránka `/cesta/` (Cesta časem) vede po předcích od dneška k nejstaršímu známému. Skládá se sama z databáze; přepis
  a snímek bere jen ze zápisů, které jsou o předkovi doložené, a snímek jen s příznakem `publish` a ve vydání `vse`.
- `rodokmen web preview --level prehled|vse [--as OS] [--port 4322] [VYDÁNÍ]` — ukáže poslední sestavené vydání (nebo
  dané) jen na tomhle počítači a napodobí přihlašovací službu; nic neukládá. `--as` je žijící osoba, která se dívá,
  `--admin` správce, `--confidential` někdo s právem „Důvěrné“, `--no-service` přihlašování vypne. Vypsaná složka `web` má stejné uspořádání jako na serveru, jde
  tedy podstrčit i skutečné službě.

- `rodokmen web deploy [--dry-run]` — integrita, sestavení, nahrání, přepnutí a ověření, že bez přihlášení nic
  neodpoví (všude 401). Selže-li cokoli, zůstane nebo se vrátí předchozí vydání.
  Nahraje jen soubory, které se liší od vydání, jež právě běží, a po výpadku další nasazení naváže. Kam se nasazuje, říká `rodokmen.toml`:
  `[site.deploy]` s `host`, `url` a případně `path` (jinak `/var/lib/rodokmen-web`). Potřebuje `ssh` bez hesla, `rsync`
  a `curl`; složky a skupinu `rodokmen` zakládá nastavení serveru, ne tenhle příkaz. Po úspěchu zapíše knihu vydání
  `data/site_releases.json` (commitni ji) a na serveru nechá tři poslední vydání. `--dry-run` jen sestaví a serveru se
  ani nedotkne. Naráz nasazuje jen jeden: na serveru po tu dobu leží zámek `deploy.lock` a tady nejde spustit
  `web build`. Zámek, který zbyl po spadlém nasazení, se sám neuvolní – příkaz vypíše, kdo a kdy ho vzal a jak ho
  zrušit. Zavřený terminál nebo `kill` mezi přepnutím a ověřením vrátí předchozí vydání.
- `rodokmen web allow ID…` — uvolní na web věci člověka, který od posledního vydání zemřel. Kdo byl v posledním vydání
  mezi žijícími a teď už není, tomu by se narození, poznámky, svatby a zápisy ukázaly samy. Vydání se proto zastaví
  (`no_longer_living`) a každou věc vypíše. U každé rozhoduje uživatel: uvolnit tímhle příkazem, nebo jí dát omezení
  `confidential` či `privacy`. Svatba a zápis vlastní omezení nemají, tam jde skrýt celý člověk (`privacy: hide`). U toho,
  kdo se podle dokladů narodil před víc než 100 lety, se jen upozorní. Kdo žil, si pamatuje kniha vydání, od prvního
  nasazení s touhle verzí.
- **Důvěrná část** (`/duverne/`) vzniká jen s `confidential = true` v `[site]` souboru `rodokmen.toml`; server ji musí
  umět hlídat. Má stránku pro každého žijícího se vším, co o něm víme, a pro zemřelé, u kterých je něco s omezením
  `confidential`. Co má `privacy`, není ani tam. Jsou to obyčejné stránky bez skriptů ve složce `duverne/` vydání, kterou
  na serveru čte jen přihlašovací služba. Obě běžná vydání o jejím obsahu nevědí, na kartě žijícího je jen skrytý odkaz,
  u všech stejný. Důvěrný dokument (`kind: document`) u zápisu, který má veřejný příběh v `sources`, je na úvodu důvěrné
  části jako kopie článku a pod příběhem na ni vede skrytý odkaz. Složku má vždy jen poslední vydání. Omezíš-li soubor, který už na webu byl, příští nasazení ho ze
  serveru smaže. Vzhled jí dává až server (`/ucet-web/styl.css`), v `web preview` je bez něj.
- **Krajina na mapě:** podrobná okolí obcí si mapa načítá při prohlížení z otevřených dat. Kdo je chce mít přímo na svém
  webu, uloží je do složky `krajina/` v projektu: `uv run --with rasterio --with shapely python
  src/rodokmen/webapp/scripts/relief.py WEB.json PROJEKT/krajina` (ze zdrojáků aplikace, potřebuje internet, `WEB.json`
  je soubor, který dostává šablona). Názvy souborů prozrazují souřadnice obcí, patří jen do soukromého projektu. Ptá se jen na čtverce krajiny, nic o rodině neposílá. Zdroje a licence jsou v `webapp/src/lib/relief.ts` a na mapě.
- Fotky HEIC se na web převádějí jen na macOS (`sips`), jinde je potřeba převést je předem na JPEG. PDF s autorem,
  názvem nebo s polohou či autorem v metadatech vloženého obrázku vydání zastaví.
- `rodokmen web contributions [--folder SLOŽKA]` — příspěvky stažené z webu (`soukrome/prispevky/`) zapíše do databáze;
  podruhé nic nezdvojí. Řádky, které nejdou zapsat, vypíše a skončí kódem 3. Soubor poslaný ke kartě žijícího (nebo
  neznámé osoby) uloží jako důvěrný do `dokumenty/duverne/`; bez řádku `/dokumenty/duverne/` v `.gitignore` ho nevezme.
  Ke kartě žijícího smí poslat fotku, dokument nebo vzkaz každý s úrovní „vše“, jakmile přihlašovací služba ohlásí, že
  to umí uložit jako důvěrné (`contribute_about` v `/api/ja`); odesílateli se obsah už nevrací.

**Nález v textu** — nejlíp místo jména žijícího napsat značku `{os-…}`. Když nejde o žijícího (jmenovec) nebo údaj není
jeho, přidej do `web_exceptions.toml` hotový blok, který nález vypíše, a doplň `reason`. Výjimka platí jen pro ten jeden
text: když se změní, kontrola se ozve znovu. Jistý žijící v „přehledu“ výjimku mít nemůže.

## Síť a brzda

Archivy po sérii rychlých dotazů blokují celou síť, proto aplikace chodí na internet jen přes brzdu: každý web má
svůj limit (`src/rodokmen/net/archives.toml`), společný pro všechny procesy na počítači. Projekt si ho může zrychlit
i zpomalit, viz „nastavení tempa“ níže.

- **kód 3** — web je zastavený (429, 403, 503, stránka o blokaci, tři neúspěšná spojení za sebou). Nezkoušet znovu
  ani jinou cestou; `brake status` řekne, do kdy. `brake unblock` jen když šlo o vlastní chybu.
- **denní limit** — ZA Opava 50 a MZA 15 snímků a stránek v prohlížeči za den (víc archiv blokuje). Počítá se každý
  `brake wait` a každý snímek stažený skriptem; po vyčerpání kód 3 do půlnoci, `brake status` ukáže, kolik zbývá.
  U těchto dvou ho projekt smí jen snížit, jinému webu dát svůj (`views_per_day`).
- **prohlížeč** — před každým krokem na archivu čeká hook sám (viz hlídač prohlížeče), bez něj se volá
  `rodokmen brake wait <web>`; co platí, řekne `brake status`. Při odmítnutí v prohlížeči `rodokmen brake stop <web>
  "důvod"`. Jeden archiv čte v prohlížeči jen jedna session Claude Code: každá stránka jí ho
  podrží dalších 20 minut a jiná session dostane chybu `being_read` s časem, kdy bude volno. Po dočtení ho hned uvolní
  `rodokmen brake release <web>`. Příkazů a skriptů se to netýká, ty řadí brzda za sebe; člověka v terminálu taky ne.
- **nastavení tempa** — v `rodokmen.toml` tabulka `[brake]` platí pro všechny weby, `[archives."<web>"]` pro jeden.
  Přesnější vyhrává: projekt u webu, aplikace u webu, projekt společně, aplikace společně. Co platí a co změnil projekt,
  ukáže `brake status`.

  ```toml
  [brake]
  browser_s = 7                  # rozestup stránek v prohlížeči (výchozí 10, nejméně 5)
  request_s = 2                  # rozestup dotazů skriptu (výchozí 2, nejméně 1)
  image_s = 0.1                  # rozestup snímků (výchozí i nejméně 0.1)
  stops_s = [1800, 7200, 28800]  # stopka po 1., 2. a dalším odmítnutí (nejméně 1800, 3600, 14400)
  views_per_day = 200            # snímků a stránek za den (výchozí bez limitu)
  connect_timeout_s = 90         # jak dlouho čekat na spojení (5–600)
  read_timeout_s = 90            # nejdelší ticho při stahování (5–600)
  hook_timeout_s = 60            # limit hooku prohlížeče, stejný jako v .claude/settings.json

  [archives."aron.vychodoceskearchivy.cz"]
  image_s = 1
  ```

  Pod dolní mez nastavit nejde. Web, který má v aplikaci vlastní tempo, má mez rovnou jemu (Porta fontium si ho žádá,
  MZA a ZA Opava blokují), jen ARON jde z 2 s na 1 s. Prohlížeč nejde pod 10 s u ZA Opava, SOA Litoměřice
  a FamilySearch, u MZA pod 15 s. Stopku po odmítnutí ani zákaz skriptů vypnout nejde.
- **vlastní skript** — `rodokmen brake run skript.py`; uvnitř `rodokmen.net.get(url)` nebo `urllib`. Knihovna
  `requests` tam není. Jedna adresa: `rodokmen brake curl URL`, shell: `rodokmen brake bash skript.sh` (`curl`
  a `python` uvnitř jdou přes brzdu, `wget` se odmítne).
- **co brzda ve skriptu nezachytí** — program spuštěný celou cestou (`/usr/bin/curl`), virtuální prostředí
  (aktivované, `.venv/bin/python`, `uv run`), `python3.13` a podobné názvy s verzí, procesy `multiprocessing` a jiné
  programy a knihovny s vlastní sítí (node, perl…). Na archiv je nepoužívat.
- **hlídač** — `rodokmen brake guard` je hook pro Claude Code, který odmítne přímý dotaz na archiv mimo brzdu
  (i přes PowerShell, Monitor a WebFetch). Oba hlídače zapne `init` i `skill install`: zapíšou `.claude/settings.json`,
  když v projektu ještě není. Soubor, který tam už je, nemění, jen upozorní, že v něm hlídač chybí; hooky k doplnění
  jsou v `src/rodokmen/net/hooks.json`.
- **hlídač prohlížeče** — `rodokmen brake guard --browser` je druhý hook, pro Claude in Chrome a vestavěný prohlížeč.
  Před krokem, který z archivu něco načte (otevření, klik, posun, tažení, klávesa, formulář, skript), počká jako
  `brake wait` a zapíše ho do deníku. Snímek obrazovky, přiblížení (zoom), čtení textu a psaní do pole nečekají.
  Odmítne zastavený archiv, vyčerpaný denní limit, archiv jiné session, dávku s více načteními z archivu a frontu delší,
  než kolik se vejde do limitu hooku. Hlídá jen známé archivy.

  `"onFailure": "block"` (Claude Code od 2.1.295) je nutné: bez něj krok po chybě nebo vypršení limitu projde. `timeout`
  má být stejný jako `hook_timeout_s`; když se liší, platí kratší. Záznam po kroku (PostToolUse) říká, co je na které
  kartě, protože klik adresu nemá. Nezachytí jediné: první přechod na archiv klikem na odkaz z cizího webu.
