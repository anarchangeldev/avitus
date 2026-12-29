# Přechod z původního skillu na Avitus

Vedeš rodokmen se skillem Jindřicha Šaršona (<https://github.com/sarsonj/rodokmen-skill>)? Avitus převezme celý projekt
jedním příkazem. Starý projekt jen čte, nic v něm nezmění a nic z něj nesmaže.

Vyzkoušeno na verzi 0.12.3; formát dat je stejný i v 0.13.1. Uložil-li sis data trochu jinak, nevadí: neznámá pole přenos
přeskočí a soubory zkopíruje všechny. Co přečíst nejde, to řekne dřív, než něco zapíše.

## Postup

1. **Aktualizuj starý projekt** původním skillem: otevři ho v Claude Code a napiš „aktualizuj projekt rodokmenu“. Přenos
   potřebuje nástroj `tools/ged_export.py`, který starší projekty nemají.
2. **Nainstaluj Avitus** podle [README](../README.md#instalace). Máš-li ho, stačí `uv tool upgrade avitus`.
3. **Založ nový prázdný rodokmen vedle starého** a přejdi do něj:

   ```sh
   avitus init ~/rodokmen-avitus --name "Rodokmen Vránových"
   ```

   ```sh
   cd ~/rodokmen-avitus
   ```

4. **Přenes starý projekt**, na konci je cesta k jeho složce:

   ```sh
   avitus --text import skill ~/rodokmen
   ```

5. **Projdi výpis.** U každého druhu dat stojí, kolik ho bylo a kolik ho je teď. Co se liší nebo nešlo přenést, je
   vyjmenované pod tím. Pak pusť kontrolu:

   ```sh
   avitus --text check
   ```

6. **Vypni starý skill** v Claude Code (`/plugin`), jmenuje se stejně a oba najednou by se pletly. Pak otevři novou složku
   v Claude Code a napiš „pokračuj v rodokmenu“.

Starou složku si nech, dokud si nejsi jistý, že máš všechno.

## Co se přenese

- **Osoby** — jména, data, místa, vztahy, poznámky, příbuzní mimo přímou linii i čísla osob z MyHeritage. Původní znění
  každého údaje zůstane u osoby jako pracovní poznámka.
- **Zápisy z matrik** — svazky a archivy, odkazy na snímky, přepisy, překlady, shrnutí, výřezy a rámečky.
- **Výzkum** — deník hledání, otázky a hypotézy, dotazy na archivy, údaje od rodiny.
- **Texty webu** — název, úvod, příběh rodu a zajímavosti. Odkazy na osoby vedou na nové karty.
- **Mapa** — obce i se souřadnicemi.
- **Soubory** — všechno z `data/`, `dokumenty/`, `vyrezy/` a `zdroje/` je navíc zkopírované v `dokumenty/stary-projekt/`.

Ve starém projektu zůstane složka `pracovni/`, nástroje, starý web a přihlašovací otázka k němu.

## Co bude jinak

- **Jistota patří údaji, ne osobě.** Starý projekt označil jako doloženou (`doc`) celou osobu. Avitus nechá doložené jen to, o čem
  některý její zápis opravdu je: narození podle křtu z téhož roku, svatbu podle oddacího zápisu, rodiče podle křtu dítěte.
  Ostatní údaje takové osoby jsou „pravděpodobné“, dokud jim zápis nepřiřadíš.
- **Kdo je v zápisu kdo**, se pozná podle roku a příbuzenství. Ostatní jsou v zápisu „zmínění“, třeba prarodiče u křtu.
- **Web se před vydáním kontroluje přísněji.** Zmiňuje-li text žijící osobu, Avitus web nevydá a řekne, kde to je. Výřezy
  zápisů mladších 100 let na web samy nejdou.
- **`avitus check` na začátku vypíše dost upozornění**, třeba příběhy bez zdrojů nebo hledání bez rozsahu. Nejsou to chyby
  přenosu; Claude je s tebou může doplňovat postupně.

## Mám jen strom na MyHeritage

Starý projekt nepotřebuješ. Na MyHeritage vyexportuj strom do GEDCOM (Rodokmen → Spravovat rodokmeny → Exportovat do
GEDCOM), soubor ulož do složky `dokumenty/` nového rodokmenu a napiš, kdo v něm jsi:

```sh
avitus --text import gedcom dokumenty/strom.ged --own "Petr Vrána 1980"
```

## Když se něco nepovede

- **„chybí tools/ged_export.py“** — vrať se ke kroku 1.
- **„nejde přečíst“ nebo „export selhal“** — ve složce starého projektu pusť `python3 -I tools/kontrola.py` a oprav, co hlásí.
- **Přenos se nedokončil** — starý projekt je beze změny. Založ další prázdný rodokmen a zkus to znovu.
- **Jinak** napiš do [Issues](https://github.com/anarchangeldev/avitus/issues) text chyby, bez jmen a údajů z rodiny.
