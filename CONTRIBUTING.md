# Jak přispět

*[English](CONTRIBUTING_EN.md)*

Díky, že chceš pomoct. Hlášení, nápady a zkušenosti s archivy zvládneš bez programování, stačí
[založit issue](https://github.com/anarchangeldev/avitus/issues/new/choose) (hlášení na GitHubu, potřebuješ k němu účet
zdarma). Zbytek stránky je hlavně pro ty, kdo chtějí měnit kód.

## Neposílej data žijících ani celé rodokmeny

Všechno na GitHubu je veřejné a historie se odtud špatně maže. Platí to pro issue, obrázky, testy i kód:

- žádné údaje žijících lidí, ani vlastní,
- žádná složka projektu, `data/`, export GEDCOM ani záloha,
- snímky obrazovky jen bez jmen, cest ke složkám a přihlášení,
- místo skutečné rodiny vymyšlená. Vránovi z Dolan z [README](README.md#první-osoba) poslouží dobře.

Našel(a) jsi místo, kde Avitus údaje sám prozradí? Napiš soukromě podle [SECURITY.md](SECURITY.md).

## Než začneš psát kód

Založ issue a popiš, co chceš změnit. Domluvíme se dřív, než tomu věnuješ večer. U překlepu nebo drobné opravy to není
potřeba.

## Příprava

Potřebuješ git, [uv](https://docs.astral.sh/uv/) a pro rodinný web [Node](https://nodejs.org) 22.18 nebo novější.

```sh
git clone https://github.com/anarchangeldev/avitus
cd avitus
uv sync
npm ci --prefix src/rodokmen/webapp
```

Bez Node to jde taky, testy webu se přeskočí. Rozpracovanou verzi spustíš přes `uv run avitus`. Zkoušej ji na projektu
s vymyšlenou rodinou, ne na svém rodokmenu.

## Test první

1. Napiš test, který ukazuje chybu nebo nové chování, a pusť ho. Musí spadnout.
2. Uprav kód, aby prošel.
3. Pusť všechno:

```sh
uv run pytest -q -n auto
uv run ruff check .
uv run ruff format --check .
uv run pyright
npm test --prefix src/rodokmen/webapp
```

Totéž pustí GitHub u každého pull requestu. Testy na síť nesahají, odpovědi archivů jsou připravené v `tests/archives`.

## Zvyklosti

- Hlášky, nápověda a návody jsou česky, názvy v kódu a komentáře anglicky.
- Jeden pull request řeší jednu věc a říká, proč je potřeba.
- Hotový pull request si autor vyzkouší u sebe, sloučí ho a vydá s další verzí. Když se hodí jen část, napíše, co upravit,
  nebo tu část převezme sám, uvede tě u ní a pull request s vysvětlením zavře.
- Do `data/` zapisují jen příkazy. Změnu formátu dat vždycky nejdřív proberme v issue.
- Co jsi převzal(a) odjinud, uveď i s licencí v [NOTICE.md](NOTICE.md).
- Pomáhal ti Claude nebo jiná umělá inteligence? V pořádku, napiš to a změnu si před odesláním sám(sama) projdi.

## Práva k příspěvku

Avitus je zdarma pro nekomerční použití a kdo na něm vydělává, potřebuje svolení autora (viz [Licence](README.md#licence)).
Aby to šlo dodržet i s tvým kódem nebo textem, platí pro příspěvky tohle:

- **Práva ti zůstávají.** Se svým příspěvkem můžeš dál dělat, co chceš.
- **Dovoluješ autorovi Avitu** (je uvedený v [LICENSE](LICENSE)) příspěvek zdarma, natrvalo a kdekoli na světě
  používat, upravovat a šířit jako součást Avitu: pod dnešní licencí PolyForm Noncommercial 1.0.0 i pod placenou komerční
  licencí.
- **Potvrzuješ, že na to máš právo:** příspěvek je tvůj, nebo u převzatých částí uvádíš zdroj a licenci, která to dovoluje.

Souhlas dáš zaškrtnutím políčka v pull requestu, bez něj změnu nepřevezmeme. Hlášení chyb a nápadů se to netýká.

## Kalendář dějin

Chybí tam mor, požár města nebo změna, která zamíchala matrikami? Kalendář je jeden soubor,
[udalosti.toml](src/rodokmen/skill/reference/udalosti.toml), a jeho hlavička vysvětluje každé pole. Programovat nemusíš,
stačí poslat událost v issue:

- rok nebo roky, co se stalo a kde (země, kraj, okres nebo obec),
- jestli je to milník, zajímavost, nebo jen pomůcka pro hledání,
- odkaz na pramen. Bez něj událost nepřevezmeme.

Události jedné rodiny sem nepatří. Ty si dej do `udalosti.toml` ve složce svého projektu, zůstanou jen u tebe.

## Šetrnost k archivům

Archivy dávají matriky na web zdarma. Kvůli nám nesmí zpomalit ani nikoho zablokovat.

- Na archiv se chodí jen přes `avitus archive` a `avitus brake`, které hlídají tempo. Platí to i při zkoušení.
- Brzdu, pauzu po odmítnutí, přihlášení ani obrázkovou kontrolu neobcházej. Takovou změnu nepřijmeme.
- Žádné stahování celých knih ani smyčky přes snímky.
- Co podmínky archivu zakazují programům nebo umělé inteligenci, to se programem nečte.

### Nový archiv

Začni šablonou [Nový archiv](https://github.com/anarchangeldev/avitus/issues/new/choose). Když se pustíš i do kódu:

1. Přečti podmínky archivu a odkaz na ně dej do issue.
2. Pravidla webu a tempo patří do `src/rodokmen/net/archives.toml`.
3. Smí-li web číst program, přidej modul do `src/rodokmen/archives/`. Společné části jsou v `base.py`, vzorem může být
   `anno.py`. Smí-li se jen v prohlížeči, stačí návod.
4. Návod pro Clauda patří do `src/rodokmen/skill/reference/archivy/`.
5. Do testu ulož malou odpověď archivu bez osobních údajů.
