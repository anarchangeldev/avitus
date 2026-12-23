# Co je převzaté a pod jakou licencí

Aplikace rodokmen je pod licencí [PolyForm Noncommercial 1.0.0](LICENSE): nekomerčně ji smíš používat, upravovat
a šířit dál, výdělečné použití licence nedovoluje. Části vyjmenované níže mají vlastní licenci a ta pro ně platí dál.

## Skill rodokmen (MIT)

Aplikace vychází ze skillu **rodokmen** Jindřicha Šaršona, <https://github.com/sarsonj/rodokmen-skill>, verze 0.12.3.
Copyright (c) 2026 Jindřich Šaršon, licence MIT: [LICENSES/MIT-rodokmen-skill.txt](LICENSES/MIT-rodokmen-skill.txt).

Převzaté doslova, nebo jen s malými úpravami:

- `src/rodokmen/archives/snippets/*.js` — kousky JavaScriptu pro čtení archivů v prohlížeči
- `src/rodokmen/net/certs/geant_tls_rsa_1.pem` — veřejný mezilehlý certifikát, jak ho měl skill
- `src/rodokmen/webapp/src/components/FamilyMap.astro` — obyčejná mapa
- `src/rodokmen/webapp/src/components/people/FanView.astro`, `src/rodokmen/webapp/src/lib/fan-view.ts` — vějíř předků

Zčásti převzaté:

- `src/rodokmen/webapp/src/layouts/Base.astro`, `src/rodokmen/webapp/src/styles/global.css`, `tokens.css`
- `src/rodokmen/webapp/src/pages/hledat.astro`, `404.astro`, `mapa.astro`, `pribehy.astro`, `index.astro`,
  `rod/[id].astro`, `rodina/[id].astro`, `src/rodokmen/webapp/src/pages-vse/vyzkum/zapisy.astro`, `zapis/[id].astro`,
  `src/rodokmen/webapp/src/components/card/Sources.astro`, `src/rodokmen/webapp/astro.config.mjs`
- `src/rodokmen/net/archives.toml` — limity a texty brzdy, `src/rodokmen/net/guard.py` — hlídač sítě
- `tests/net/test_rules.py`, `test_state.py`, `test_brake.py` — texty a chování brzdy, proti kterým se zkouší

Přepsané podle nástrojů skillu, místy se stejnými výrazy, adresami a hláškami:

- `src/rodokmen/net/brake.py`, `state.py`, `curl.py`, `cache.py`, `src/rodokmen/commands/cache.py` — `slusne.py`, `cache.py`
- `src/rodokmen/archives/*.py` — `aron_search.py`, `aron_img.py`, `portafontium.py`, `soal_zoomify.py`,
  `policie_prihlasky.py`, `anno.py`, `anno_snap.py`, `kramerius.py`, `matricula_dl.sh`, `matricula_batch.sh`, `mista.py`
- `src/rodokmen/images/*.py`, `src/rodokmen/commands/image.py` — `vyrez.py`, `ramecek.py`, `overit.py`, `mapa_knihy.py`,
  `folio.py`
- `src/rodokmen/gedcom/ftb.py`, `dates.py`, `src/rodokmen/exchange/export/diff.py`, `privacy.py` — `ftb_export.py`,
  `ged_import.py`, `ged_export.py`
- `src/rodokmen/queries/idea_rules.py`, `src/rodokmen/webapp/src/lib/fan.ts` — `napady.py`, `fan_chart.py`

Skill pro Clauda v `src/rodokmen/skill/` z něj vychází také.

## Písma (SIL Open Font License 1.1)

- **Literata** — `src/rodokmen/webapp/src/fonts/literata-*.woff2`, copyright 2017 The Literata Project Authors,
  [znění licence](src/rodokmen/webapp/src/fonts/LICENSE-literata.txt)
- **Source Sans 3** — `src/rodokmen/webapp/src/fonts/source-sans-3-*.woff2`, copyright Google Inc. podle přiloženého
  souboru, [znění licence](src/rodokmen/webapp/src/fonts/LICENSE-source-sans-3.txt)

## Knihovny webu

Knihovny z `package.json` v repozitáři nejsou, stáhne je `npm ci` a každá má svou licenci. Přiložená je jen úprava
knihovny **topola** (`src/rodokmen/webapp/patches/`), která je pod licencí Apache 2.0
([znění licence](LICENSES/Apache-2.0-topola.txt)).

## Otevřená data krajiny

Základ mapy `src/rodokmen/webapp/src/relief/base.json` je vyrobený z těchto dat:

- **Copernicus DEM GLO-30** (výšky) — produced using Copernicus WorldDEM-30 © DLR e.V. 2010–2014 and © Airbus Defence
  and Space GmbH 2014–2018 provided under COPERNICUS by the European Union and ESA; all rights reserved
- **ESA WorldCover 2021** (lesy, pole, zástavba) — © ESA WorldCover project 2021 / Contains modified Copernicus Sentinel
  data (2021) processed by ESA WorldCover consortium, licence CC BY 4.0
- **Natural Earth** (velké řeky a hranice států) — volné dílo

Podrobné čtverce, které si projekt vyrobí do složky `krajina/`, mají navíc domy, cesty a potoky z **OpenStreetMap**
(© přispěvatelé OpenStreetMap, licence ODbL). Krajinu, kterou si prohlížeč skládá za běhu, dodávají OpenFreeMap
(© OpenMapTiles, data OpenStreetMap), ČÚZK (DMR 5G a DMP 1G, licence CC BY 4.0) a Mapterhorn. Web zdroje vypisuje u mapy.
