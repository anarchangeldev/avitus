# Mapy stabilního katastru a domy (Archiv ČÚZK)

Kde stál dům s číslem popisným: `https://ags.cuzk.gov.cz/archiv` (jen prohlížeč).
- **Indikační skici** (1824–43) jsou lepší než císařské otisky: mají čísla domů a u pozemků jméno majitele („N. 13“ = patří
  k domu čp. 13). Dům bez pozemků mimo ves = domkář bez polí. Jméno majitele samotného domu bývá jen v písemném operátu.
- **Postup:** najdi katastrální území, klikni na obec → „Indikační skici“ → ID rastru. Skica pak jde otevřít přímo
  `https://ags.cuzk.gov.cz/archiv/openmap.html?typ=skicic&idrastru=ID` (otisk `typ=cioc`), načítá se asi 20 s. Osada často
  nemá vlastní katastr, hledej sousední obec.
- **Ostrý výřez vsi:** stránka kreslí mapu voláním `…/ImageServer/exportImage` s `bbox` (S-JTSK) a `size`. Vezmi poslední takovou
  adresu z `performance.getEntriesByType('resource')`, `bbox` přepočítej na ves, `size` dej 2000–4000 px ve stejném poměru
  a obrázek ulož ze stránky. Token v adrese nevypisuj. Jen výřezy vsí pro rodinu, žádné hromadné stahování listů.
- **Morava:** odkaz vede do prohlížeče MZA, skripty jsou zakázané (`mza.md`): jen přiblížit a snímek obrazovky.
- **Čtení:** v budově je **červeně číslo popisné** a **černě stavební parcela**; záměna přečte celou ves obráceně. Žlutá stavba
  je dřevěná, růžová zděná. Popisky bývají vzhůru nohama, u měst bývá střed prázdný.
- **Dnešní adresa** podle čísla popisného: RÚIAN (ČÚZK). Staré centrum mívá čísla stejná od 19. století, předměstí
  a vesnice je měnily. Dnešního vlastníka nezjišťuj, je to údaj o žijícím člověku.
