# Porta fontium (SOA Plzeň, západní Čechy)

- **Obec → knihy:** `rodokmen archive search portafontium "Obec"` najde všechny knihy s obcí v popisu, i civilní matriky
  okresních úřadů. Je z toho vidět, kdy obec přešla k jiné faře. Portál hledá i historické a podobné názvy: knihy
  stejnojmenných obcí jiných far vyřaď podle seznamu obcí. Nic? Zkus jiný tvar, německý název nebo sousední obec.
- **Knihy jedné fary:** `--opt by=parish`. Stejnojmenné fary mají v adrese příponu okresu; správnou ukáže hledání podle obce.
  Co je jen v poznámce ke knize, hledání podle obce mine: zkus i knihy okolních far.
- **Jiné církve a úřady:** `--opt by=parish --opt category=ceskoslovenska` (`okresni-urad`, `evangelicka`, `pravoslavna`…).
  Církev československá má rejstřík vzadu v knize.
- **Kniha:** `rodokmen archive volume portafontium KNIHA` vypíše signaturu, text desky a obsah. U knih po vesnicích říká,
  na kterých foliích je která obec.
- **Snímek:** `rodokmen archive image portafontium KNIHA ČÍSLO`. Číslo je pořadí v prohlížeči, soubory nesou číslo folia
  (`…_0951` = folio 95), takže při souvislé foliaci je snímek ≈ folio. Odkaz z cizího rodokmenu s `…_0450` je tedy folio
  45, ne snímek: stáhni i sousední.
- `rodokmen archive link` potřebuje, aby byla kniha předtím načtená (`archive volume`).
- Jmenné hledání portál nemá, indexy jsou jen uvnitř knih (v seznamu označené `i`).
- Portál si v `robots.txt` žádá pomalé tempo. Brzda ho drží, série snímků proto trvá: stahuj `archive fetch` na pozadí.
- Číslo v rejstříku knihy s více oddíly bývá **původní strana oddílu obce**, ne folio: posun zjisti na jednom zápisu.
- **SOA Plzeň od 1. 11. 2026 nedělá badatelům písemné rešerše.** Žádost tam neplánuj; nabídni badatelnu nebo genealoga.

## Civilní matriky (bez vyznání, 1920–1949)
Samy rejstřík nemají, ale jsou k nim souhrnné; začni jimi:
| rejstřík | co pokrývá |
|---|---|
| `plzen-okresni-urad-43` | zemřelí okresu Plzeň 1915–1949; svazek II = kniha 09, IV = 18, V = 19, VI = 23, VII = 26, VIII = 28, IX = 31, X = 35, XI = 40 |
| `plzen-okresni-urad-45` | zemřelí Plzeň-venkov, kniha 41 |
| `plzen-okresni-urad-42` | oddaní okresu Plzeň |
| `kralovice-okresni-urad-17` | zemřelí okresu Kralovice 1910–1949 |
| `plzen-137` | zemřelí fary Plzeň 1906–1939, i lidé z okolí, kteří zemřeli v nemocnici |
| `stary-plzenec-46` | zemřelí fary Starý Plzenec 1708–1944 |

Knihy 28, 31 a 35 mají hlavně úmrtí přímo v Plzni; kdo zemřel doma na vsi, je v 19 a 23 (do 1938) a 41 (po 1947).

## Sčítání lidu 1857–1921
1. `rodokmen archive search portafontium "okres" --opt by=census` vypíše okresy a roky (dotaz může být i prázdný `""`).
2. `… "Obec" --opt by=census --opt district=soap-pn/1921/okres-plzen` vypíše obce okresu. Okres Plzeň 1869–1910 má `amp`.
3. Jeden dům je jedna kniha: `rodokmen archive volume portafontium census/soap-pn/1921/OBEC/cp001`, pak `archive image`.

Ukáže sourozence, nemanželská vnoučata, rodiště a odkdy v obci bydleli. Domácnost bývá na dvou i více snímcích. Data narození
jsou o dny i roky vedle, ověř je ve křtu.

## Kroniky obcí a škol
`rodokmen archive search portafontium "Obec" --opt by=chronicle --opt archive=soap-ro` (Rokycany; `soap-ps` Plzeň-sever,
`soap-kt` Klatovy, `soap-do` Domažlice). Vypsané id dej `archive volume` a `archive image`. Kulisa pro příběh i jména; čti
jen roky, kdy tam rodina žila, cituj pár slov.

## Úřední knihy
- **Gruntovní knihy a urbáře** (záložka Úřední knihy, i okresní archivy kraje): knihu najdi v prohlížeči (Vyhledávání →
  Úřední knihy, místo a typ „pozemková kniha“) a příkazům dej její celou adresu. Nečti ji ze snímku okna, stáhni snímek
  a čti po pruzích (`../matriky.md`, Když se zápis nedaří přečíst).
