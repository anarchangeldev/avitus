# Porta fontium (SOA Plzeň, západní Čechy)

- **Obec → knihy:** `rodokmen archive search portafontium "Obec"` najde všechny knihy s obcí v popisu, i civilní matriky
  okresních úřadů. Je z toho vidět, kdy obec přešla k jiné faře. Portál hledá i historické a podobné názvy: knihy
  stejnojmenných obcí jiných far vyřaď podle seznamu obcí. Nic? Zkus jiný tvar, německý název nebo sousední obec.
- **Knihy jedné fary:** `--opt by=parish`. Stejnojmenné fary mají v adrese příponu okresu; správnou ukáže hledání podle obce.
- **Kniha:** `rodokmen archive volume portafontium KNIHA` vypíše signaturu, text desky a obsah. U knih po vesnicích říká,
  na kterých foliích je která obec.
- **Snímek:** `rodokmen archive image portafontium KNIHA ČÍSLO`. Číslo je pořadí v prohlížeči, soubory nesou číslo folia
  (`…_0951` = folio 95), takže při souvislé foliaci je snímek ≈ folio. Odkaz z cizího rodokmenu s `…_0450` je tedy folio
  45, ne snímek: stáhni i sousední.
- `rodokmen archive link` potřebuje, aby byla kniha předtím načtená (`archive volume`).
- Jmenné hledání portál nemá, indexy jsou jen uvnitř knih (v seznamu označené `i`).
- Portál si v `robots.txt` žádá pomalé tempo. Brzda ho drží, série snímků proto trvá.
- **Gruntovní knihy a urbáře** (záložka Úřední knihy, i okresní archivy kraje): knihu najdi v prohlížeči (Vyhledávání →
  Úřední knihy, místo a typ „pozemková kniha“) a příkazům dej její celou adresu. Nečti ji ze snímku okna, stáhni snímek
  a čti po pruzích (`../matriky.md`, Když se zápis nedaří přečíst).
