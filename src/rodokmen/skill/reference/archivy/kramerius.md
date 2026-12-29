# Kramerius NK ČR (české noviny, ročenky, adresáře)

Kdy se noviny vyplatí a co je v nich riziko: `anno.md`.

- **Hledání v textu:** `rodokmen archive search kramerius 'text_ocr:"Jan Novák" AND datum_begin:[1900 TO 1910]'`, víc `--opt rows=100`.
  Stránku otevři v prohlížeči. Dílo, které není volné, vrátí 403: je to licence, ne blokace.
- **Zamčený svazek v NDK** (berní rula 1654 i její generální rejstřík, edice soupisu 1651): stránky otevřít nejde, hledat v textu ano:
  `rodokmen archive search kramerius 'text_ocr:Novák' --opt volume=uuid:ed965480-9fd9-11e5-a7d7-005056827e52` (rejstřík berní ruly).
  Jiný svazek najdeš `--opt library=ndk`, jeho uuid je v adrese na ndk.cz.
  - Řádek rejstříku: jméno, kraj, díl, strana, ves, okres, panství, povolání. Je-li useknutý, hledej další slovo z něj, frázi
    `text_ocr:"novák jan"` nebo blízkost `text_ocr:"novák rokycany"~8`.
  - Přepis je strojový a pravopis dobový: J čte jako f, Jelínek je i Gelinek. „Nenalezeno“ proto nic nedokazuje.
  - Cituj jen řádky o předcích; zápis je bez výřezu, tedy `probable`.
- Snímek stránky příkazem nejde, výstřižek je snímek obrazovky.
