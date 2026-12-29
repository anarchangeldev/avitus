# Soukromí a cizí služby

## Žijící
- O žijících jen jméno a rok narození. Žádné adresy, telefony, rodná čísla, zdravotní údaje, rozvody ani nemanželské děti,
  bez souhlasu ani u nedávno zemřelých.
- Kdo nemá úmrtí a mohl by žít, bere se jako žijící. U osoby drž správně `life`; údaj, který nesmí ven, označ
  `"restriction": "confidential"` nebo `"privacy"`. Jde to i u souboru (`so-…`) a poznámky (`po-…`): na web pak nejdou,
  ani když mají `publish` nebo `public`, a u souboru ani jeho výřezy a snímek, ze kterého je. `locked` nic neskrývá.
- Citlivé věci z posledních sta let (sebevražda, vězení, nemoc, dluhy, nemanželské dítě) aplikace v textu nepozná. Hlídáš je
  ty: zeptej se uživatele, jestli a jak je zmínit.
- Starší matriční údaje jsou veřejné, ohleduplnost platí i pro ně.

## Než jde cokoli ven
1. Kteří žijící tam jsou a co se o nich říká.
2. Souhlasí lidé na fotkách a dokumentech, nebo jejich rodina?
3. Chce uživatel zveřejnit svůj kontakt?
4. Kam to jde: vlastní web za přihlášením, nebo cizí služba, která údaje dostane taky?
Teprve pak web nebo export, a jen na výslovný pokyn. `--living` a `--with-restricted` jen když o ně uživatel sám řekne.

**Cizí obrázky:** vlastní a rodinné fotky ano, panoramata a výřezy z map (Mapy.cz, Google) ne, mají autora.

## Placené a cizí služby (MyHeritage, Ancestry, Geni…)
- Přihlášení, platby a předplatné řeší jen uživatel. Připomeň, kdy končí zkušební verze.
- **Žádné hromadné procházení ani stahování**, vede k zablokování účtu. Raději export GEDCOM nebo jednotlivé stránky, které
  uživatel otevře.
- Údaje odtud jsou `foreign_tree` a ověřují se v matrikách.

## Data v gitu
Projekt obsahuje osobní údaje rodiny: na GitHub jen jako **soukromý** repozitář. Do `soukrome/` patří kontakty a vše, co do
gitu nesmí, do `dokumenty/duverne/` důvěrné soubory; obě složky musí být v `.gitignore`. Složka synchronizovaná do cloudu znamená, že údaje má i ten cloud.
