# ARON (SOA Zámrsk, východní Čechy)

- **Svazky podle obce:** `rodokmen archive search aron "Obec"`. Popis obsahuje druh knihy a všechny obce farnosti.
  Víc slov odděl čárkou, v popisu musí být všechna (`"Vinice,Hořice"`): tak se rozliší stejnojmenné obce.
- **Jiné fondy** (sčítání lidu, některé gruntovní knihy, kroniky): `--opt fond="název fondu"`, delší seznam `--opt max=200`.
- **Podle signatury:** `rodokmen archive search aron 2069 --opt by=sign`. Druh knihy přidej jako slovo: `"Obec,index"`.
- **Svazek a snímek:** `rodokmen archive volume aron ID` (popis, počet snímků a koncept pramene),
  `rodokmen archive image aron ID 57` na orientaci, `--level 0` na čtení, `--box` jen část stránky.
  Celý snímek se stáhne jednou, další výřezy téže stránky už archiv nic nestojí.
- **Trvalý odkaz:** `rodokmen archive link aron ID 57`.
- U starých far hledej nejdřív **souhrnné indexy** přes mnoho let, často sahají do 17. století.
- Obec nenalezena? Zkus název bez přívlastku („Lhota“ místo „Horní Lhota“) a starý název. Matriky před rokem asi 1784
  bývají ve faře sousedního města a indexy fary mají oddíly po vesnicích („Copulati Gross Lhota“).
- Evangelické sbory mají signatury „R …“ a hledání podle obce je najde.
- Stahuj jen to, co čteš, žádné celé svazky.
