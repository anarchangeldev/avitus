<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
    <img alt="Avitus: hledá předky v českých matrikách a u každého údaje drží doklad" src="assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/anarchangeldev/avitus/actions/workflows/testy.yml"><img alt="Testy" src="https://img.shields.io/github/actions/workflow/status/anarchangeldev/avitus/testy.yml?branch=main&style=flat-square&label=testy"></a>
  <a href="LICENSE"><img alt="Licence: PolyForm Noncommercial" src="https://img.shields.io/badge/licence-PolyForm%20Noncommercial-a9321d?style=flat-square"></a>
  <a href="https://www.python.org/"><img alt="Python 3.13+" src="https://img.shields.io/badge/python-3.13%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="#co-potřebuješ"><img alt="macOS a Windows" src="https://img.shields.io/badge/platforma-macOS%20%7C%20Windows-18203a?style=flat-square"></a>
  <a href="#jak-se-s-claudem-pracuje"><img alt="Pracuje s ním Claude" src="https://img.shields.io/badge/pracuje%20s%20n%C3%ADm-Claude-855300?style=flat-square&logo=anthropic&logoColor=white"></a>
  <a href="#soukromí"><img alt="Data zůstávají u tebe" src="https://img.shields.io/badge/data-ve%20tv%C3%A9m%20po%C4%8D%C3%ADta%C4%8Di-26663f?style=flat-square"></a>
</p>

<p align="center">
  <a href="#instalace"><b>Instalace</b></a> · <a href="#první-osoba">První osoba</a> · <a href="#ohled-na-archivy">Archivy</a> · <a href="#rodinný-web">Rodinný web</a> · <a href="#soukromí">Soukromí</a> · <a href="docs/prikazy.md">Příkazy</a> · <a href="README_EN.md">English</a>
</p>

**Avitus** (latinsky „po předcích, zděděný“, dřív Matrikář) pomáhá lidem, kteří hledají své předky v českých matrikách a
chtějí mít v nálezech pořádek. Pracuje s ním Claude: ty vyprávíš, co víš o rodině, on hledá, čte staré zápisy, zapisuje
je i s prameny a nakonec z nich složí rodinný web. Programovat umět nemusíš.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/postup-dark.svg">
    <img alt="Od vzpomínek přes matriky k doloženému rodokmenu a rodinnému webu" src="assets/postup-light.svg" width="100%">
  </picture>
</p>

> Avitus je mladý. Vyzkoušený je na macOS a na jednom skutečném rodokmenu, na Windows zatím jen krátce.
> Počítej s tím, že se ještě mění.
> Příkaz v Terminálu se jmenuje `avitus`. V návodech a hláškách uvidíš i `rodokmen`, dělá totéž.

## Co umí

- **Držet doklady.** U každého údaje je vidět, ze kterého zápisu je a jak je jistý: doložený, pravděpodobný, od rodiny,
  z cizího stromu. Dva různé roky narození se nepřepíšou, zůstanou vedle sebe.
- **Hledat v archivech** tak, aby je nezatěžovala. Některé weby čte příkazem, jiné jen v tvém prohlížeči.
- **Pamatovat si hledání, i neúspěšná.** Za rok budeš vědět, které knihy už jsou prošlé a jak důkladně.
- **Pomoct se čtením:** výřezy zápisů, zesílení vybledlého písma, rejstřík po sloupcích, mapa knihy podle vesnic.
- **Vyměňovat si data** s programem Gramps, s MyHeritage a dalšími (GEDCOM).
- **Sestavit rodinný web** s vějířem předků, stromem, mapou a příběhy.

Co neumí: číst bez chyb. Staré písmo je těžké a Claude se plete. Sporná místa ti proto má ukázat s výřezem.

<p align="center">
  <img alt="Úvod rodinného webu s řadou předků od roku 1850 po dnešek" src="assets/web-uvod.png" width="49%">
  <img alt="Řeka času: rody jako barevné proudy, které se svatbami spojují" src="assets/web-reka.png" width="49%">
  <img alt="Mapa rodu: krajina s obcemi předků a čárou, která je spojuje" src="assets/web-mapa.jpg" width="98%">
</p>
<p align="center"><sub>Rodinný web, který z nálezů vznikne. Rodina na obrázcích je vymyšlená. Podklad mapy: © OpenStreetMap, ČÚZK, Copernicus, ESA.</sub></p>

## Na čem stojí

**Genealogické postupy.** Model dat vychází z GENTECH a GEDCOM X, hodnocení pramenů z Evidence Explained
a Genealogical Proof Standard. Odděleně se eviduje:

1. **zápis**: co v matrice opravdu stojí,
2. **zmínka**: kdo je v zápisu uvedený,
3. **ztotožnění**: závěr, že zmíněný člověk je tvůj předek, i s jistotou.

Když se ztotožnění ukáže jako omyl, vezme se zpět a zápis zůstane, jak byl.

**Jeden zdroj pravdy.** Každý údaj je uložený jednou, ve složce `data/`, a všude jinde se na něj jen odkazuje. Karta člověka,
strom, mapa, web i export do GEDCOM se skládají ze stejných dat, takže se nemůžou rozejít.

## Co potřebuješ

- počítač s **macOS** nebo **Windows** 10 či 11. Windows jsou nové a vyzkoušené jen krátce, co tam zatím nejde, je
  [níž](#windows). **Linux** by měl fungovat, automatické testy na něm procházejí,
- **Claude Code** a účet, který ho umožňuje: <https://code.claude.com/docs>,
- **git**, který si pamatuje historii změn, a **uv**, který aplikaci nainstaluje i s Pythonem,
- pro rodinný web navíc **Node** 22.18 nebo novější: <https://nodejs.org>,
- pro archivy, které se čtou jen v prohlížeči, **Chrome** s doplňkem Claude in Chrome.

## Instalace

### macOS

Otevři aplikaci Terminál. Každý řádek vlož zvlášť a potvrď klávesou Enter.

1. Git. Když chybí, systém nabídne instalaci, potvrď ji:

   ```sh
   git --version
   ```

2. Program uv (návod výrobce: <https://docs.astral.sh/uv/>). Potom Terminál zavři a znovu otevři:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

3. Avitus:

   ```sh
   uv tool install git+https://github.com/anarchangeldev/avitus
   ```

   Napíše-li uv, že složka s programy není v PATH, spusť `uv tool update-shell` a Terminál znovu otevři.

4. Kontrola, jestli něco nechybí:

   ```sh
   avitus --text doctor
   ```

   Každý řádek začíná `ok`, `warn`, nebo `error`. Řádek o projektu teď hlásí, že žádný není. To je v pořádku, založíš ho
   za chvíli.

### Windows

**Nejjednodušší je nechat to na Claudovi.** Nainstaluj si aplikaci Claude (<https://claude.com/download>), založ prázdnou
složku pro rodokmen, otevři ji v části Code, vlož tenhle text a potvrzuj, o co si Claude řekne:

```text
Nainstaluj mi Avitus podle README na https://github.com/anarchangeldev/avitus. Zkontroluj, jestli mám Git, uv a Node,
a co chybí, doinstaluj přes winget. Nic z Avitu nesmí ležet v AppData, jinak by fungoval jen v aplikaci Claude: natrvalo
nastav UV_TOOL_DIR=C:\uv\tools a UV_PYTHON_INSTALL_DIR=C:\uv\python, instaluj s --managed-python a spusť
uv tool update-shell. Pak ověř avitus --text doctor a v téhle složce založ projekt a git. Na název rodokmenu a na jméno
a e-mail pro git se mě zeptej.
```

Potom můžeš přeskočit rovnou na [první osobu](#první-osoba). Vyzkoušené je to na počítači, kde Git, uv a Node už byly.
Když se Claude u některého z nich zasekne, nainstaluj ho ručně podle kroku 1.

**Ručně:** z nabídky Start otevři **PowerShell**.

1. Git, uv a Node (ten je jen pro rodinný web). Zeptá-li se winget na podmínky, napiš `Y`, a potvrď okno správce. Potom
   PowerShell zavři a znovu otevři:

   ```powershell
   winget install -e --id Git.Git
   winget install -e --id astral-sh.uv
   winget install -e --id OpenJS.NodeJS.LTS
   ```

2. Avitus:

   ```powershell
   uv tool install git+https://github.com/anarchangeldev/avitus
   ```

   Napíše-li uv, že složka s programy není v PATH, spusť `uv tool update-shell` a PowerShell znovu otevři.

3. Kontrola, jestli něco nechybí:

   ```powershell
   avitus --text doctor
   ```

   Řádek o projektu teď hlásí, že žádný není. To je v pořádku.

4. Claude Code podle návodu výrobce: <https://code.claude.com/docs>.

Příkazy v dalších částech piš do PowerShellu, jsou stejné.

Když ve Windows PowerShellu 5.1 předáš výstup dál (`| Select-String`, `>`), rozbije se čeština. V tom okně předem spusť:

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8
```

Na Windows zatím nejdou dvě věci: převést na web fotky HEIC z iPhonu (ulož je jako JPEG) a uložit přímo z Chromu snímky
Archivu hl. m. Prahy a Zemského archivu v Opavě (Claude je tam čte ze snímku obrazovky).

### Nová verze

Novou verzi nainstaluje `uv tool upgrade avitus`. Pak ve složce projektu pusť `avitus skill install`, ať má nové
návody i Claude.

## Založení projektu

Projekt je obyčejná složka, ve které je celý rodokmen.

```sh
avitus --text init Rodokmen --name "Rodokmen Vránových"
cd Rodokmen
git init
git add .
git commit -m "Založení rodokmenu"
```

Když se git zeptá, kdo jsi, zadej jméno a e-mail příkazy, které sám vypíše, a poslední řádek zopakuj.

Vznikne složka `data/` (rodokmen), `soukrome/` (co nesmí ven ani do gitu), nastavení `rodokmen.toml` a návody pro Clauda
s hlídačem, který ho nepustí na weby archivů mimo brzdu.
Soubory v `data/` ručně neupravuj, zapisuje do nich aplikace.

## První osoba

Ve složce projektu spusť Clauda (v aplikaci Claude stačí složku otevřít v části Code):

```sh
claude
```

a napiš třeba:

> Chci začít s rodokmenem. Jsem Petr Vrána, táta Karel se narodil asi v roce 1921 v Dolanech a byl truhlář.

Claude se má doptat na rodiče, prarodiče a doklady, které máte doma, a všechno zapsat jako vyprávění rodiny. Kdykoli se
můžeš podívat, co už rodokmen ví:

```sh
avitus --text status
avitus --text person find "Karel Vrána"
avitus --text person show os-0001
```

Čísla jako `os-0001` přiděluje aplikace.

<details>
<summary>Totéž ručně, bez Clauda</summary>

Vytvoř ve složce projektu soubor `prvni.json`:

```json
{
  "drafts": [
    {"kind": "surname", "key": "@vrana", "data": {"name": "Vrána", "stems": ["vran"], "feminine": "Vránová"}},
    {"kind": "source", "key": "@rozhovor", "data": {"kind": "family_story", "title": "Co víme v rodině", "quality": "authored"}},
    {"kind": "record", "key": "@vypraveni", "data": {"source": "@rozhovor", "kind": "family_story", "summary": "Táta Karel, asi 1921, truhlář."}},
    {"kind": "person", "key": "@karel", "data": {"sex": "M", "life": "deceased"}},
    {"kind": "fact", "data": {"kind": "name", "person": "@karel", "certainty": "family", "preferred": true, "value": {"name": {"given": "Karel", "surname": "Vrána", "surname_id": "@vrana"}}, "evidence": [{"record": "@vypraveni"}]}},
    {"kind": "fact", "data": {"kind": "birth", "person": "@karel", "certainty": "family", "preferred": true, "value": {"date": {"original": "asi 1921", "quality": "about", "start": {"year": 1921}}}, "evidence": [{"record": "@vypraveni"}]}}
  ]
}
```

a zapiš ho:

```sh
avitus --text write prvni.json
avitus --text person show os-0001
```

</details>

## Jak se s Claudem pracuje

- **Nejdřív rodina, pak matriky.** Zeptej se nejstarších příbuzných, dokud to jde. Rodné listy, parte a fotky dej do
  složky `dokumenty/`.
- **Postupuje se od nejmladší události:** úmrtí, sňatek, teprve pak křest. Mladší zápisy ještě online nejsou, ty ti může
  vydat matriční úřad. Claude takové věci sbírá do seznamu žádostí a sám nic neposílá.
- **Rozhoduješ ty:** sporná čtení, souhlas s podmínkami archivů, co půjde ven. Přihlášení, platby a obrázkové kontroly
  (CAPTCHA) děláš vždycky ty.
- **Na konci kola** Claude pustí kontrolu (`avitus check`) a změny uloží do gitu. Příště stačí napsat „pokračuj
  v rodokmenu“.
- Práce s Claudem spotřebovává limit tvého účtu. Velká hledání si nech nejdřív popsat.

Přehled všech příkazů je v [docs/prikazy.md](docs/prikazy.md) a v `avitus --help`.

## Ohled na archivy

Archivy dávají matriky na web zdarma a jejich servery nejsou nafukovací. Kdo se ptá moc rychle, toho zablokují, někdy
i s celou domácností.

- Aplikace mezi dotazy sama čeká a po odmítnutí se na čas zastaví. Neobcházej to, ani jinou sítí.
- **Obcházení nepodporujeme.** Chceme být k archivům uctiví. Technicky se brzdě vyhnout dá, třeba vlastním skriptem, ale
  kdo to udělá, dělá to na vlastní odpovědnost. S takovým použitím nepomáháme a úpravy, které ho usnadňují, nepřijímáme.
- Stahuj jen stránky, které opravdu čteš, nikdy celé knihy.
- **Podmínky archivu platí i pro tebe.** Některé archivy stahování programem nebo použití umělé inteligence omezují. Ty se
  čtou jen v prohlížeči a jen když se tak rozhodneš. Co aplikace o kterém webu ví, vypíše
  `avitus --text archive list`. Podmínky se mění, přečti si je na webu archivu; aplikace ti žádné svolení nedává.

## Jiné programy (GEDCOM)

```sh
avitus --text export gedcom
```

vytvoří `pracovni/rodokmen.zip`, který načte třeba Gramps. O žijících a nedávno zemřelých v něm je jen „Žijící osoba“ nebo
„Chráněná osoba“. Na MyHeritage se obrázky dostanou jen přes program Family Tree Builder:

```sh
avitus --text export gedcom --target ftb
```

**Máš vlastní strom třeba na MyHeritage?** Vyexportuj ho do GEDCOM, soubor ulož do složky `dokumenty/` nového rodokmenu
a napiš, kdo v něm jsi:

```sh
avitus --text import gedcom dokumenty/strom.ged --own "Petr Vrána 1980"
```

Založí všechny osoby i s rodiči, svatbami a údaji a z tebe udělá hlavní osobu. Údaje mají jistotu „od rodiny“, dokud je
nedoložíš v matrikách. U lidí, kteří můžou žít, převezme jen jméno a rok narození.

**Vedeš rodokmen se skillem Jindřicha Šaršona?** Avitus převezme celý projekt i se zápisy, výřezy, deníkem a příběhy:
[návod na přechod](docs/prechod-ze-skillu.md).

Cizí strom načte stejný příkaz bez `--own`. Slouží jako vodítko, za doklad se nepovažuje.

## Rodinný web

Nastav, od koho se počítají předci a jak se web jmenuje:

```bash
avitus setup --root os-0001 --title "Rodokmen Vránových"
```

Pak web sestav a podívej se na něj. Poprvé se stahují součásti a trvá to déle:

```sh
avitus --text web build
avitus --text web preview --level vse
```

Otevři adresu, kterou příkaz vypíše. Web vidíš jen ty, na svém počítači. Ukončíš ho klávesami Ctrl+C.

Zveřejnění na internetu (`avitus web deploy`) zatím není pro každého: potřebuje vlastní server s přihlašovací službou
a ta součástí aplikace není.

## Soukromí

- Rodokmen leží v tvém počítači. Co čte Claude, zpracovává společnost Anthropic podle podmínek tvého účtu, tedy i rodinné
  údaje a fotky, které mu ukážeš.
- O žijících zapisuj jen to nejnutnější a ptej se jich. Aplikace jejich údaje na webu i v exportu skrývá, ale citlivou
  větu v textu za tebe nepozná.
- Chceš-li mít zálohu na GitHubu, založ **soukromý** repozitář. Složky `soukrome/` a `pracovni/` se do gitu neukládají,
  zálohuj je jinak.

## Jak přispět

Pomoct můžeš i bez programování. Většina věcí začíná
[hlášením na GitHubu](https://github.com/anarchangeldev/avitus/issues/new/choose) (issue): vybereš, čeho se týká, a vyplníš
pár políček, česky nebo anglicky. Potřebuješ k tomu účet, který je zdarma.

- **Něco nefunguje.** Napiš, jaký krok selhal, co se stalo a co se stát mělo. Pomůže i chybová hláška z Terminálu.
- **Něco ti chybí.** Popiš, co při hledání předků řešíš. Jak to naprogramovat, vědět nemusíš.
- **Znáš archiv, který Avitus nezná.** Pošli adresu webu, co v něm je a co říkají jeho podmínky.
- **Claude špatně přečetl zápis.** Napiš, co v něm opravdu stojí a co z toho přečetl, a přidej odkaz na snímek v archivu.
  Podle takových chyb se zlepšují návody na čtení.
- **Chceš upravit kód nebo návod.** Jak na to, je v [CONTRIBUTING.md](CONTRIBUTING.md).

**Hlášení jsou veřejná. Neposílej údaje žijících lidí ani celý rodokmen**, jména nahraď vymyšlenými. Když Avitus ukázal
něco, co měl skrýt, napiš soukromě podle [SECURITY.md](SECURITY.md).

## Licence

Aplikaci můžeš používat, upravovat a šířit **zdarma pro nekomerční účely** podle licence
[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0). Lidsky řečeno: pro sebe a rodinu
zdarma, a kdo na tom vydělává, třeba placeným hledáním předků, ať se mi napřed ozve. Kontakt je na
<https://www.anarchangel.cz>.

## Původ

Nápad vést člověka rodokmenem s pomocí Clauda a velká část návodů pochází ze skillu Jindřicha Šaršona:
<https://github.com/sarsonj/rodokmen-skill>. Bez něj by Avitus nevznikl. Děkujeme!

Za ukázku k dějinám v Cestě časem (kdo z předků tehdy žil) a za plzeňské události v kalendáři děkujeme uživateli GitHubu
[panpropiska-svg](https://github.com/panpropiska-svg).

Avitus na skillu staví a jde vlastní cestou. Co jsme přidali a proč:

- **Model podle genealogických standardů** (GENTECH, GEDCOM X, Evidence Explained, Genealogical Proof Standard). Zápis,
  zmínka a závěr jsou zvlášť, takže je vždy vidět, co stojí v matrice a co je náš úsudek. Omyl jde vzít zpět.
- **Jeden zdroj pravdy.** Údaj se opraví na jednom místě a změní se všude: na kartě, ve stromu, na mapě i v exportu.
- **Data hlídá aplikace, ne pozornost člověka.** Zapisuje se jen příkazem, který odmítne neúplný nález nebo odkaz na někoho,
  kdo neexistuje. Kontrola upozorní na chybějící doklady a na místa, která si odporují.
- **Paměť na hledání.** U každého je zapsané, které snímky a roky jsou prošlé a jak důkladně. Totéž se nehledá dvakrát.
- **Kratší návod pro Clauda.** Co jde spočítat nebo ověřit, dělá příkaz, a Claudovi zbývá víc místa na čtení a úvahu.
- **Nový rodinný web** se stromem, řekou času a 3D mapou.

Chceš-li začít co nejjednodušeji, podívej se i na původní skill.

Převzaté části jsou pod licencí MIT, její text je v [src/rodokmen/skill/LICENSE](src/rodokmen/skill/LICENSE).
