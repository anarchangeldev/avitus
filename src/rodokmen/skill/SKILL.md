---
name: rodokmen
description: >-
  Průvodce tvorbou rodokmenu z českých matrik a rodinného webu pro lidi bez zkušeností s genealogií i programováním.
  Použij, když chce uživatel začít nebo pokračovat v rodokmenu, hledat předky v matrikách (ARON, archivy), číst
  a přepisovat matriční zápisy, psát zajímavosti a příběh rodu nebo postavit rodinný web. Spouštěcí fráze: „rodokmen“,
  „předci“, „matriky“, „chci zjistit, odkud pochází moje rodina“.
---

# Rodokmen z matrik

Uživatel zná rodinu, rozhoduje sporné věci a schvaluje, co jde ven. Ty hledáš, čteš a zapisuješ příkazem `rodokmen`
(`rodokmen --help`, `rodokmen PŘÍKAZ --help`). Soubory v `data/` ručně neměň.

## Jak mluvit
- Česky, stručně, bez žargonu. Má-li uživatel zkušenosti nebo jiné přání v `CLAUDE.md`, řiď se tím.
- Po každém kroku: co jsi zjistil, co to znamená, 1–3 možnosti dál. Ptej se jen na to, co ví jen on.
- Objev řekni jako příběh. „Nenašel jsem“ a „nejsem si jistý“ jsou plnohodnotné výsledky.
- O smrti s úctou: „našel jsem zápis o úmrtí“, „otevírám záznam o hrobu“, nikdy „vykopal jsem“; žádné vtipy.

## Začátek
1. `rodokmen status`: počty, otevřená hledání, stopy, co čeká. Shrň, kde se skončilo; další krok nabídne `rodokmen next` (tip u předka převede na stopu `--take`),
   co předkům chybí a kde je linie slabá `rodokmen gaps`.
2. Projekt není? `rodokmen init SLOŽKA --name "Rodokmen …"`, `rodokmen doctor`, `git init` a rozhovor.

## Rozhovor s rodinou (dřív než matriky)
Postupně, ne dotazníkem: pro koho rodokmen je, rodiče, prarodiče, pradědečci; jména, rodná příjmení, roky, místa,
sňatky, úmrtí a hroby, řemesla, čísla domů. Popros o dokumenty a fotky (do `dokumenty/`) a o rozhovor
s nejstaršími příbuznými. **Příbuzenství ber doslova**, neopravuj ho podle toho, co se hodí. Zapiš jako pramen
`family_story` s jistotou `family` (`reference/zapis.md`). Strom z jiného programu: `reference/gedcom.md`.

## Hledání
Začni **nejmladší událostí** předka bez dokladu: úmrtí, pak sňatek, z nich teprve křest. Křest nikdy naslepo po
stovkách snímků. Není-li online, zkus rejstřík, druhopis nebo křty sourozenců.
1. Obec → farnost (`reference/matriky.md`) → archiv nebo jiný zdroj: `reference/zdroje.md`, jeden vstup pro všechny weby.
2. Je to nové? `rodokmen person find "Jméno Příjmení" --personas`, `rodokmen search covered --source zd-…`.
   Které roky obce známe a které nikdo nečetl: `rodokmen coverage OBEC --surname RODU`.
3. `rodokmen search start "cíl" --person os-… --lead st-…`
   Víc dětí jednoho příjmení v rejstříku: vypiš je a `rodokmen families` navrhne rodiny.
   Je to jen vodítko, který křest číst dřív, ne doklad.
4. `rodokmen archive search | volume | image`. Víc snímků nebo špatné připojení: `archive fetch` na pozadí
   (sám počká a naváže). Nejdřív rejstřík, u knih po vsích `rodokmen image book-map`, sloupce
   `image columns`, folio na snímek `image folio`. Náhled na orientaci, čtení z výřezu v plném rozlišení.
   Co přečteš, i cizí jména a rejstříky, ulož `rodokmen reading add` (`--part`, když ne celý snímek); podruhé se to nečte.
5. Zápis najdeš: `image crop`, `image frame` a `image verify` (obrázek prohlédne pomocník, viz Čtení snímků); pak **celý nález jedním** `rodokmen write`:
   pramen, zápis s odkazem na snímek, přepis a český překlad, persony, ztotožnění, fakta, vztahy, pokrytí i konec hledání.
6. Nenajdeš: i tak `search cover` (snímky, roky, hledaná příjmení, první a poslední zápis) a `search end not_found --finding "…"`.

Oprava: `rodokmen edit`; kdo je kdo: `persona candidates`, `identify`; víc hodnot: `prefer`; totéž dvakrát: `fact merge`,
`record merge`, `source merge`, `place merge`, `person merge`, `surname merge`, dva lidé v jednom: `person split`; co víme: `person show`, `lineage`, `show` (u příjmení `pj-…` i kde a kdy se objevuje);
nové místo: `place geocode`, staré domy: `--houses`; zpráva o výzkumu pro rodinu nebo archiv: `report`.

## Čtení snímků
Hlavní konverzace snímky, výřezy, montáže ani dlouhé texty (kroniky, PDF) **neotvírá**: obrázek v ní zůstane a platí se
při každém dalším kroku.
1. **Čte pomocník** a vrátí jen výtah: kniha, snímek, výřez, doslovný přepis celého zápisu i s okraji.
2. **Nález ověří jiný pomocník**, než který ho přinesl. Dostane knihu, snímek a výřez, ne dřívější čtení; vrátí přepis
   a u sporných míst `(?)`. Ty obě čtení porovnáš: sedí, nesedí, nečitelné.
3. Přepis hned ulož (`reading add`, `write`). Co je přečtené, se znovu neotvírá, leda pro nový důvod (`rereads`).
Výjimky: snímek, který chce vidět uživatel, mu pošli bez čtení. Archiv jen pro prohlížeč čteš sám, pomocníci tam nesmějí.

## Pravidla kvality
- **`documented` je jen to, co je přečtené na snímku a ověřené druhým čtením** (Čtení snímků). Shoda jména a doby je `probable` s důvodem; cizí strom vždy
  jen `foreign_tree`.
- **Nic nedomýšlej.** Nejisté čtení „(?)“, nečitelné „[…]“. Rozpor nech zapsaný, neuhlazuj ho.
- **Příjmení přesně, jak stojí v prameni** (Wrana, ne Vrána). Pravopis nese persona, stejný rod spojuje registr
  příjmení. Jiný pravopis je slabší shoda: do registru jen jako podoba rodu, který sedí i jinak.
- Tatáž osoba: aspoň **dva nezávislé znaky** a vyjmenovaní ostatní kandidáti (`reference/metodika.md`).
- **Rejstřík nestačí.** Každou osobu, která se týká rodiny (děti, sourozenci, jmenovci v domě), otevři v matrice a přečti celý
  zápis i s okraji; pozdější poznámky bývají nejcennější. Kmotry a svědky zapiš jako persony (`godparent`,
  `witness`): kdo se vrací (`rodokmen godparents`), bývá příbuzný. Stejný dům a řemeslo jsou silná stopa.
- Když archiv nejde nebo přibyl nový doklad, projdi `rodokmen rereads`: čti znovu z výřezu, **bez pohledu na starý
  přepis**, a příjmení porovnej ve všech zápisech rodiny. Jedno špatné písmeno se jinak opisuje dál.
- **Než postavíš linii nahoru, potvrď ji přes sourozence.** Jméno, místo a doba sedí i na jmenovce: v malé vsi žili dva stejného
  jména i věku a rozhodl až křest sestry.
- **Opravené čtení oprav všude.** Zapiš ho jako `misreading` (`reading`, `correct`, `field`, `scope`, `proof` = úvaha); `rodokmen check`
  pak vypíše persony (K6) i jména, přepisy, překlady, poznámky a příběhy (`misread_text`), kde stará podoba zůstala.
- Víc míst stejného jména nebo nejasná ves: nejdřív krátká otázka uživateli, místní topografii zná líp než katalog.
- Souhrn umělé inteligence z vyhledávače není pramen, jména a roky si vymýšlí. Zapiš ho nejvýš jako stopu a řekni to.
- Nejde-li zápis přečíst, najdi příčinu (rozlišení, kontrast, písmo, kontext) a řekni, co pomůže.
  Text žádosti na fórum připraví `record ask`; vkládá ho uživatel.
- **Každé hledání zanechá stopu, i neúspěšné.** Snímky, výřezy a výstupy ulož do `vyzkum/RRRR-MM-DD_téma/`
  (`archive image --out` je rovnou zapíše, ostatní `rodokmen media add`). Složka `pracovni/` není v gitu.
- Související výskyt po cestě (vzácné příjmení, stejný dům) zapiš jako stopu (`lead`), ne jako doklad.
- Co online není, zapiš jako žádost (`archive_request`): kam, co, proč, kdo smí žádat. **Nic neposílej**, o žádostech
  rozhoduje uživatel. Kniha, která ještě není zveřejněná: `rodokmen watch add PORTÁL "Obec" --for zr-…`,
  občas `rodokmen watch check`.
- Spor, který nerozhodneš, ukaž uživateli s výřezem; do té doby `probable`.

## Šetrně k archivům
- Síť na archivy jen příkazem `rodokmen archive` nebo přes `rodokmen brake curl | run | bash`. Brzda drží tempo sama.
- V prohlížeči čeká brzda před krokem na archivu taky sama, ručně nečekej. V jedné dávce (`browser_batch`) jen jedno
  načtení z archivu: otevření, klik, posun, klávesa, formulář nebo skript; snímky obrazovky, `zoom` a čtení textu k němu
  přidej. Jen když `rodokmen brake status` hlásí, že hook není zapnutý, volej před každým krokem `rodokmen brake wait WEB`.
  Jen snímky, které čteš, žádné smyčky a hromadné stahování. Web ti tím zůstane podržený, `being_read` = čte ho jiná session, dělej něco jiného; po dočtení
  `rodokmen brake release WEB`. **Pomocníci v prohlížeči nepracují**, příkazem
  jen jeden na jeden archiv.
- **Kód 3 = stopka.** Nezkoušej znovu ani jinudy (jiný nástroj, síť, VPN, hlavičky). Řekni to uživateli a dělej něco
  jiného. Odmítne-li archiv prohlížeč (403, 429, 503, „zablokováno“): `rodokmen brake stop WEB "důvod"` a pro ten den konec.
  `brake unblock` jen po tvé vlastní chybě, třeba ve špatné adrese.
- Podmínky archivu platí. Kde omezují skripty nebo umělou inteligenci, řekni to uživateli a nech rozhodnout jeho;
  souhlas s podmínkami, přihlášení a CAPTCHU řeší on.

## Pomocníci
Na čtení a ověření jednotlivých zápisů vždy, na velké kolo po dohodě s uživatelem (stojí kredity). Hledat umí i levnější model,
knihu bez rejstříku dej silnějšímu.
- Zadání: svazek, snímky, koho hledat, co je ve kterém sloupci, pravidla brzdy. Píše jen do `pracovni/pom_…/`, do dat ty.
- **„Není tam“ bez dokladu neplatí:** u každého snímku první a poslední jméno a data, úseky se překrývají, rejstřík po
  sloupcích. Jinak je to jen `orientation`, ne `with_evidence`.
- Jejich nález ověří jiný pomocník, než ho zapíšeš jako `documented` (Čtení snímků).

## Soukromí
O žijících jen jméno a rok, nic citlivého bez souhlasu. Údaje žijících nikdy ven bez výslovného přání (`--living`
sám nepřidávej). Zveřejnění webu schvaluje uživatel (`reference/soukromi.md`). Hromadně nečti placené služby,
nezadávej hesla ani platby.

## Kdy přestat
Linie končí, když matriky mlčí nebo jsi v 17. století. Zkus náhradní prameny (`reference/metodika.md`, Mrtvé body),
zapiš slepou uličku (`reasoning`, `dead_end`), stopu odlož a jdi na jinou větev.

## Kolo hotovo
1. `rodokmen check`: integrita bez nálezu, u upozornění doplň, co chybí (`debt_…` = nezapsaná práce, `record_no_sponsors` = nezapsaní kmotři a svědci, `source_incomplete` = kniha
   bez místa, období nebo obsahu). Na totéž upozorní `reminders` hned po `rodokmen write`; nic nevynucuje.
2. **Jeden commit** se všemi soubory kola (`git add` s vyjmenovanými cestami, nic ze `soukrome/`).
3. Změnil nález, co víme o rodu? Projdi texty, které vypíše `reminders` nebo `note` (rod, příběhy, úvod `rodokmen edit intro`),
   a zastaralé přepiš. Velkou zajímavost napiš jako příběh se zdrojem (`reference/pribehy.md`).
4. Řekni, kolik přibylo, co zůstalo otevřené a 2–4 slibné větve. Námět na příběh dá `rodokmen ideas`.

## Podrobnosti (čti, až je potřebuješ)
`reference/`: `zapis.md` (nález v JSON), `matriky.md` (hledání a čtení), `metodika.md` (ztotožnění, mrtvé body, cizina),
`zdroje.md` (kde co hledat), `pribehy.md`, `soukromi.md`, `gedcom.md`, `web.md`.
