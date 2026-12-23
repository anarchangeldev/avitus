# SOA Litoměřice (digi.soalitomerice.cz, severní Čechy)

Knihu a adresy snímků najdeš v prohlížeči, snímky stahuje příkaz.
- `https://digi.soalitomerice.cz/digitalnibadatelna/` má na vstupu automatické ověření (chvíli „počítá“, projde samo).
- **Hledání:** ikona Matriky a obec do pole **„Místo / Lokalita“** (hlavní fulltext vrací všechny matriky), Enter. Znáš-li
  signaturu, dej ji do pole „Signatura“ a dostaneš jeden výsledek. Počet na stránku přepni jedním výběrem, stránky neprocházej.
- Svazek otevři kliknutím ve výsledcích a **na detailu ověř signaturu**; přímá adresa `vysledekDetail/…` ukáže jiný svazek.
  „Územní rozsah“ (obce knihy) čti první. Knihy bývají rozdělené po obcích s vlastním stránkováním a rejstříkem na konci.
- **Adresy snímků:** na záložce snímků téhož svazku spusť úryvek `soal-addresses` jen s čísly, která opravdu čteš, nejvýš
  pár najednou. Adresu nikdy neskládej, složka se mění i uvnitř jedné knihy.
- **Snímek:** `rodokmen archive image soal "CELÁ ADRESA" ČÍSLO --level 0`.
- **Blokace aplikace** přijde už po 25–100 rychlých krocích (listování, Zpět, `fetch`). Ohlásí ji stránka „!“ s **HTTP 200**
  (asi 116 bajtů), kontroluj obsah. Pak `rodokmen brake stop soalitomerice.cz "blokace"` a aspoň 35 minut nic, další pokusy ji
  prodlužují. Vždy jen jedna smyčka, žádné `Promise.all`.
