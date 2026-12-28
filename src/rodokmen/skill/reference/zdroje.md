# Kde hledat: archivy a všechny ostatní zdroje

**Seznam je v `zdroje.toml`.** Najdi v něm téma (`matriky` podle oblasti, `noviny`, `erby`, `vojsko`, `majetek`, `řemesla`, `hroby`…),
pak přečti návod z `guide`. Co zkusit podle toho, kým předek byl, nabídne
`person show` a `next`. Tempo a zákazy archivů řekne `rodokmen archive list`.

- **Pořadí:** matriky, pak zdroje, které člověka jmenují. `about = "místo"` říká, jak se tam žilo, o člověku nic nedokazuje.
- **Jmenovec bez další shody (dům, řemeslo, příbuzný, datum) je stopa** (`lead`), ne doklad. Slovníky a databáze jsou opis,
  najdi pramen, ze kterého čerpají.
- `checked = false` nikdo neověřil. Weby se mění, první použití zkontroluj.
- **Kroniky** obcí a škol mívá archiv oblasti, mladší často jen v badatelně. O žijících z nich nic nevypisuj.
- `badatelna` = nejde to na dálku, zapiš žádost (`archive_request`).
- **Hrob:** kdo v něm je, ví správa hřbitova. **DNA** jen z rozhodnutí uživatele: autosomální test najde bratrance asi do
  5. kolene, Y-DNA ověří společného předka po meči. Žijící příbuzné kontaktuje jen uživatel.

## Prohlížeč
- Archiv: tempo drží hook sám (SKILL.md – Šetrně k archivům), v Playwrightu ho držíš ty přes `rodokmen brake wait WEB`.
  „Hlídač prohlížeče“ krok odmítl? Přečti si důvod a zařiď se podle něj, jinou cestu nehledej. Stránka s náhledy celé knihy je tolik dotazů, kolik má miniatur. Ostatní weby: jen pár stránek, které čteš.
- Snímek se nenačetl? Podívej se do síťových požadavků. Při 403, 429 nebo 503 skonči: `rodokmen brake stop WEB "HTTP 403 v prohlížeči"`.
- Připravený kód do stránky vypíše `rodokmen --text archive snippet NÁZEV` (jména ukáže `--help`). Souřadnice nebo čísla snímků
  na začátku přepiš. Je pro Playwright (`browser_evaluate`), pro Claude in Chrome přidej `--chrome`, jinak vrátí jen `{}`.
- **Claude in Chrome zahodí výstup** s adresou s parametry nebo dlouhým hexem („BLOCKED“): vracej jen `pathname`, pomlčky v UUID
  nahraď mezerami. Výstup se ořízne asi na 1000 znaků. Souřadnice ze snímku obrazovky násob `innerWidth / šířka snímku`.
- Bez prohlížeče pro Clauda otevře snímek uživatel, přiblíží zápis a pošle snímek obrazovky.

## Web, který tu není
1. Přečti podmínky a `robots.txt`. Zakazují-li skripty nebo umělou inteligenci, jen prohlížeč a rozhoduje uživatel.
2. Matriky bývají ve fondu „Sbírka matrik“; najdi svazek podle obce a let a trvalý odkaz na snímek.
3. Snímek ulož tlačítkem webu. Skriptem jen přes `rodokmen brake curl | run`, po jednom a jen to, co čteš.
4. Jiné tempo zapiš do `rodokmen.toml` (`[archives."web"]`), osvědčený postup do `CLAUDE.md` projektu.
