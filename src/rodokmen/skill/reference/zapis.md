# Zápis nálezu (`rodokmen write`)

Nález je jeden soubor JSON a zapíše se celý, nebo vůbec. Ulož ho do `pracovni/` a pusť `rodokmen write pracovni/nalez.json`.
Chyba řekne, které pole nesedí; hotovou entitu ukáže `rodokmen show ID`, a tak poznáš i tvar polí, která tu nejsou.

- **`drafts`** nové entity (`kind`, `key`, `data`) bez `id` a `attribution`. `"@klic"` v poli i ve značce textu (`{@klic}`) zastupuje
  ID entity z téhož nálezu; existující entita se píše svým ID.
- **`updates`** úpravy: `{"id": "st-0001", "set": {…}, "append": {…}, "unset": […], "change_items": […]}`. Samostatně `rodokmen edit`.
  Jednu větu v delším textu: `"replace": {"text": [{"old": "…", "new": "…"}]}` (`old` musí být v poli právě jednou).
- **`search`** pokrytí a konec běžícího hledání.

## Řetěz: pramen → zápis → persona → osoba
| co | `kind` | poznámka |
|---|---|---|
| archiv, úřad | `repository` | jednou |
| matrika, rozhovor, dokument | `source` | koncept dá `rodokmen archive volume`; `quality`: `original`, `derivative` (opis, rejstřík), `authored` |
| jeden zápis v ní | `record` | `locator` (`frame`, `folio`, `page`), `url` snímku, `transcript` (`original`, `czech`), `media` |
| člověk, jak ho zápis jmenuje | `persona` | `original` doslova; `role`, `details`, `relations` |
| příjmení | `surname` | registr rodů, před první personou s tím jménem |
| skutečný člověk | `person` | `sex`, `life`: `deceased`, `living`, `unknown` |
| persona = osoba | `identification` | vždy `reason` |
| údaj o osobě | `fact` | `evidence` = zápis a persona; `preferred` jen u jednoho |
| vztahy | `parent_child`, `couple` | víc kandidátů na rodiče = víc vztahů, `preferred` jeden |
| místo | `place` | koncept dá `rodokmen place geocode` |
| výzkum | `lead`, `reasoning`, `archive_request` | stopa s cestami, závěr, žádost do archivu |
| rodina a web | `family_question`, `note`, `article`; texty úvodu a patičky jen `rodokmen edit intro` a `footer` | viz `pribehy.md` |

Dítě ve křtu bývá zapsané jen křestním jménem: persona pak příjmení nemá a dostane ho až osoba.

## Vyprávění rodiny
Nejdřív `rodokmen search start "Rozhovor s rodinou"`. O žijících jen jméno.

```json
{
  "drafts": [
    {"kind": "surname", "key": "@vrana", "data": {"name": "Vrána", "stems": ["vran"], "feminine": "Vránová"}},
    {"kind": "source", "key": "@rozhovor", "data": {"kind": "family_story", "title": "Rozhovor s rodinou, prosinec 2026", "quality": "authored"}},
    {"kind": "record", "key": "@vypraveni", "data": {"source": "@rozhovor", "kind": "family_story", "summary": "Kdo jsou rodiče a prarodiče Petra Vrány."}},
    {"kind": "persona", "key": "@p_petr", "data": {"record": "@vypraveni", "role": "principal", "names": [{"original": "Petr Vrána", "given": "Petr", "surname": "Vrána", "surname_id": "@vrana"}]}},
    {"kind": "persona", "key": "@p_karel", "data": {"record": "@vypraveni", "role": "father", "names": [{"original": "Karel Vrána", "given": "Karel", "surname": "Vrána", "surname_id": "@vrana"}], "details": [{"kind": "birth_date", "value": {"original": "asi 1921", "quality": "about", "start": {"year": 1921}}}, {"kind": "occupation", "value": "truhlář"}], "relations": [{"to": "@p_petr", "kind": "parent_of"}]}},
    {"kind": "person", "key": "@petr", "data": {"sex": "M", "life": "living"}},
    {"kind": "person", "key": "@karel", "data": {"sex": "M", "life": "deceased"}},
    {"kind": "identification", "data": {"persona": "@p_petr", "person": "@petr", "state": "accepted", "certainty": "family", "reason": "vypráví o sobě"}},
    {"kind": "identification", "data": {"persona": "@p_karel", "person": "@karel", "state": "accepted", "certainty": "family", "reason": "otec vypravěče"}},
    {"kind": "fact", "data": {"kind": "name", "person": "@petr", "certainty": "family", "preferred": true, "value": {"name": {"given": "Petr", "surname": "Vrána", "surname_id": "@vrana"}}, "evidence": [{"record": "@vypraveni", "persona": "@p_petr"}]}},
    {"kind": "fact", "data": {"kind": "name", "person": "@karel", "certainty": "family", "preferred": true, "value": {"name": {"given": "Karel", "surname": "Vrána", "surname_id": "@vrana"}}, "evidence": [{"record": "@vypraveni", "persona": "@p_karel"}]}},
    {"kind": "fact", "data": {"kind": "birth", "person": "@karel", "certainty": "family", "preferred": true, "value": {"date": {"original": "asi 1921", "quality": "about", "start": {"year": 1921}}}, "evidence": [{"record": "@vypraveni", "persona": "@p_karel"}]}},
    {"kind": "parent_child", "data": {"parent": "@karel", "child": "@petr", "kind": "biological", "certainty": "family", "preferred": true, "evidence": [{"record": "@vypraveni", "persona": "@p_karel"}]}},
    {"kind": "lead", "data": {"kind": "research_question", "state": "new", "title": "Kde se narodil {@karel}", "description": "Rodina zná jen rok.", "about": ["@karel"], "paths": [{"text": "Úmrtní list u rodiny, pak matrika narozených", "mode": "family", "state": "open"}]}}
  ],
  "search": {"cover": [{"source": "@rozhovor", "thoroughness": "with_evidence"}], "end": {"result": "found", "finding": "Základ rodiny podle vyprávění."}}
}
```

## Zápis z matriky
Nejdřív `rodokmen search start "…" --person os-… --lead st-…`, snímek stáhni s `--out vyzkum/…` (zapíše se sám)
a `rodokmen image crop … --from SNÍMEK`. Výřez vypíše vlastní nález (`draft`): jeho `drafts` a `updates` přidej do tohoto
a klíče výřezů dej do `media` zápisu. Výřez má `"publish": false`; má-li být na webu a není na něm nic o žijících, nastav
`true`.

Příjmení persony (`surname`) piš přesně jako v `original`, i s koncovkou; rod určuje `surname_id`.
Jiný pravopis téhož rodu potřebuje kmen v registru, rovnou ve stejném vstupu:
`"updates": [{"id": "pj-0001", "append": {"stems": ["wran"]}}]` (chyba K1 ho napíše přesně).
Běžné koncovky (Wranowa, Wranovi, Wranow, Novotné, Novotných) nejsou jiný pravopis: persona je přesně
podle pramene, do `stems` nic.

```json
{
  "drafts": [
    {"kind": "surname", "key": "@kral", "data": {"name": "Král", "stems": ["kral"], "feminine": "Králová"}},
    {"kind": "repository", "key": "@archiv", "data": {"kind": "archive", "name": "Zkušební archiv"}},
    {"kind": "source", "key": "@kniha", "data": {"kind": "parish_register", "title": "Matrika narozených Dolany 1915–1925", "repository": "@archiv", "quality": "original"}},
    {"kind": "place", "key": "@dolany", "data": {"kind": "village", "names": [{"text": "Dolany"}]}},
    {"kind": "record", "key": "@zapis", "data": {"source": "@kniha", "kind": "birth", "locator": {"frame": "15", "folio": "12v"}, "date": {"original": "3. května 1921", "start": {"year": 1921, "month": 5, "day": 3}}, "place": {"place": "@dolany", "original": "Dolany", "house_number": "12", "house_number_kind": "conscription"}, "transcript": {"original": "Karel, syn Josefa Vrány, truhláře v Dolanech č. 12, a Anny roz. Králové (?)", "czech": "Karel, syn Josefa Vrány, truhláře v Dolanech čp. 12, a Anny rozené Králové (?)."}, "url": "https://archiv.example/kniha/15"}},
    {"kind": "persona", "key": "@d", "data": {"record": "@zapis", "role": "child", "information": "primary", "names": [{"original": "Karel", "given": "Karel"}]}},
    {"kind": "persona", "key": "@o", "data": {"record": "@zapis", "role": "father", "names": [{"original": "Josef Vrána", "given": "Josef", "surname": "Vrána", "surname_id": "pj-0001"}], "details": [{"kind": "occupation", "value": "truhlář"}], "relations": [{"to": "@d", "kind": "parent_of"}]}},
    {"kind": "persona", "key": "@m", "data": {"record": "@zapis", "role": "mother", "names": [{"original": "Anna roz. Králová", "given": "Anna", "surname": "Králová", "surname_id": "@kral", "uncertain": true}], "relations": [{"to": "@d", "kind": "parent_of"}, {"to": "@o", "kind": "spouse_of"}]}},
    {"kind": "person", "key": "@josef", "data": {"sex": "M", "life": "deceased"}},
    {"kind": "person", "key": "@anna", "data": {"sex": "F", "life": "deceased"}},
    {"kind": "identification", "data": {"persona": "@d", "person": "os-0002", "state": "accepted", "certainty": "documented", "reason": "jméno, rok a řemeslo otce podle rodiny, dům čp. 12"}},
    {"kind": "identification", "data": {"persona": "@o", "person": "@josef", "state": "accepted", "certainty": "documented", "reason": "otec v zápisu"}},
    {"kind": "identification", "data": {"persona": "@m", "person": "@anna", "state": "accepted", "certainty": "documented", "reason": "matka v zápisu"}},
    {"kind": "fact", "data": {"kind": "name", "person": "@josef", "certainty": "documented", "preferred": true, "value": {"name": {"given": "Josef", "surname": "Vrána", "surname_id": "pj-0001"}}, "evidence": [{"record": "@zapis", "persona": "@o"}]}},
    {"kind": "fact", "data": {"kind": "name", "person": "@anna", "certainty": "documented", "preferred": true, "value": {"name": {"given": "Anna", "surname": "Králová", "surname_id": "@kral"}}, "evidence": [{"record": "@zapis", "persona": "@m"}]}},
    {"kind": "fact", "key": "@narozeni", "data": {"kind": "birth", "person": "os-0002", "certainty": "documented", "value": {"date": {"original": "3. května 1921", "start": {"year": 1921, "month": 5, "day": 3}}, "place": {"place": "@dolany", "house_number": "12", "house_number_kind": "conscription"}}, "evidence": [{"record": "@zapis", "persona": "@d"}]}},
    {"kind": "parent_child", "data": {"parent": "@josef", "child": "os-0002", "kind": "biological", "certainty": "documented", "preferred": true, "evidence": [{"record": "@zapis", "persona": "@o"}]}},
    {"kind": "parent_child", "data": {"parent": "@anna", "child": "os-0002", "kind": "biological", "certainty": "documented", "preferred": true, "evidence": [{"record": "@zapis", "persona": "@m"}]}},
    {"kind": "couple", "data": {"partners": ["@josef", "@anna"], "certainty": "documented", "evidence": [{"record": "@zapis"}]}},
    {"kind": "archive_request", "data": {"label": "ZA-01", "title": "Úmrtí Josefa Vrány", "state": "collected", "what": "Úmrtí {@josef}", "why_not_online": "kniha je na matričním úřadě", "who_may_ask": "potomek", "where": "matriční úřad", "why": "úmrtní zápis uvede místo narození a rodiče", "related": ["@josef"]}}
  ],
  "updates": [{"id": "st-0001", "change_items": [{"field": "paths", "index": 0, "expect": {"mode": "family"}, "set": {"state": "done"}}], "set": {"state": "confirmed"}}],
  "search": {"cover": [{"source": "@kniha", "frames": "10-20", "years": {"start": 1920, "end": 1922}, "target": {"surnames": ["Vrána"], "record_kinds": ["birth"]}, "thoroughness": "with_evidence", "first_entry": "Antonín Beran, 2. 1. 1920", "last_entry": "Marie Zajícová, 30. 12. 1922"}], "end": {"result": "found", "finding": "Narození {os-0002} na snímku 15."}}
}
```

Má-li osoba údaj už od rodiny, nový fakt zapiš bez `preferred` a pak `rodokmen prefer tv-…`; starý zůstane jako rozpor.

## Opravené čtení
```json
{"drafts": [
  {"kind": "reasoning", "key": "@proc", "data": {"kind": "conclusion", "state": "valid", "text": "Tři pozdější zápisy mají jasně Král."}},
  {"kind": "misreading", "data": {"reading": "Krel", "correct": "Král", "field": "surname", "scope": ["ci-000012"], "proof": "@proc"}}
]}
```
`field`: `surname`, `given`, `place`, `date`, `other`. Prázdný `scope` platí pro celý rodokmen, jinak jen pro zápisy (`ci-…`), persony (`vy-…`)
a texty o jejich lidech. Hledá se od začátku slova: mění-li se jméno skloňováním (Havel, Havla), zadej kmen. Pak oprav, co vypíše `check`.

## Datum
`original` doslova a rozklad: `{"original": "asi 1921", "quality": "about", "start": {"year": 1921}}`.
Datum narození **vypočtené z věku** má skutečnou rezervu ±2 roky i u věku na měsíce: nezužuj podle něj hledání.
`quality`: `stated`, `about`, `calculated` (z věku), `estimated`. `modifier`: `exact`, `before`, `after`, `between`, `from_to`
(poslední dva mají i `end`). Nejisté čtení: `"uncertain_reading": true`. Nerozluštěné datum má jen `original`.

## Hledání
- `thoroughness`: `with_evidence` (každý snímek přečtený, první a poslední zápis známe), `orientation`, `index_only`.
- `result`: `found`, `not_found`, `partial`, `unavailable` (online není; přidej `archive_request`).
- Snímek stažený do `vyzkum/` (`archive image`, `archive fetch`, `cache store` s `--out`) se zapíše sám k hledání session,
  k jinému s `--search hl-…`. Celý snímek je jen na disku: necommituj ho. Výřez (`--box`) do gitu patří.
- Ostatní soubory: `rodokmen media add CESTA… --kind …`, i víc najednou; různé údaje souborů dá `--list SOUBOR.json`.
  Ukládej je mimo `pracovni/`, ta se do gitu nedostane.
  Soubor ke staršímu hledání: `--search hl-…`.
- Celý snímek získaný jinak (třeba snímek obrazovky): `media add … --disk-only --origin ODKAZ`
  a necommituj ho.
