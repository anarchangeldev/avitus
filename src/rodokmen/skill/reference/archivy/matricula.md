# Matricula (data.matricula-online.eu: Rakousko, Bavorsko, část Polska)

- Bez přihlášení, hledání podle jmen nemá. Seznam knih: `…/de/oesterreich/DIECÉZE/FARNOST/?page=N`; snímek
  `…/ID/?pg=SNÍMEK` je zároveň trvalý odkaz.
- Adresu obrázku počítá stránka sama a po čase vyprší. Otevři knihu v prohlížeči, klikni na stránku (`.docview-pagelink`)
  a adresu vezmi z `performance.getEntriesByType('resource')`.
- `rodokmen archive image matricula "ADRESA OBRÁZKU" SNÍMEK --level 0`; víc stránek: soubor řádků „snímek adresa“
  a `rodokmen archive batch matricula SOUBOR`. Jen stránky, které čteš.
- Začátek rejstříku najdeš v popiscích snímků (`labels` v HTML knihy, třeba „04-Index Taufe_0001“).
- Vojenské matriky tam nejsou, jsou ve vídeňském Kriegsarchivu.
