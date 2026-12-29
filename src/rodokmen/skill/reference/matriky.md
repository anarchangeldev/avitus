# Jak číst matriky – praktický návod

## Druhy knih
| Zkratka | Kniha | Co v ní je | Proč je cenná |
|---|---|---|---|
| **N** | narození (křty), *Liber natorum / baptisatorum*, *Geburtsbuch* | datum narození a křtu, dům (čp.), dítě, rodiče (od ~1784 i jejich rodiče a bydliště), kmotři, porodní bába | pohlaví, legitimita, rodiče matky → další generace |
| **O** | oddaní (sňatky), *Liber copulatorum*, *Trauungsbuch* | datum, dům, ženich a nevěsta (věk, stav, náboženství), jejich rodiče, svědci | **nejlepší první cíl** – otevírá dvě rodiny naráz |
| **Z** | zemřelí, *Liber defunctorum*, *Sterbebuch* | datum úmrtí a pohřbu, dům, jméno, věk, příčina | věk → odhad roku narození, stav (vdova po…) |
| **I** | index (rejstřík) k N/O/Z | jméno → datum / strana | rychlé hledání; **index bývá neúplný**, negativní výsledek v indexu nic nedokazuje – a „v rejstříku není“ ověř čtením po sloupcích (Čtení písma) |

Ostatní prameny (sčítání 1857–1921, soupis 1651, gruntovní knihy, vojsko, noviny): `zdroje.md`. Sčítání 1930 je běžně nepřístupné.

## Lhůty (zákon 301/2000 Sb.)
Do archivu (a tedy online) jde svazek, až od jeho **posledního** zápisu uplyne: narození **100 let**, sňatky **75**, úmrtí **30**.
Mladší knihy má matriční úřad. **Ten počítá lhůtu u každého zápisu zvlášť** (§ 25b): starší zápis vydá **komukoli**
i z knihy, kterou ještě má, a dovolí do ní nahlédnout. Mladší dostane jen osoba, které se týká, nebo člen rodiny (manžel, partner,
rodiče, děti, sourozenci, prarodiče, vnuci, pravnuci) s doložením příbuzenství. Žádej **doslovný výpis**, má i okrajové poznámky.
Totéž platí pro sbírku listin a druhopisy do roku 1958. Slovensko: `metodika.md`.

Katalogy uvádějí **i svazky, které jsou ještě na úřadě** („MATRIKA JE DOSUD ULOŽENA NA MATRIČNÍM ÚŘADĚ“, 0 příloh). Tu poznámku
přečti dřív, než hledáš snímky, a zapiš žádost (`archive_request`) i s místem uložení. Zkus **samostatný rejstřík** (I-N, I-O, I-Z)
nebo **druhopis**, bývá online a dá aspoň datum a dům. Narození zhruba po roce 1910 často online nejsou, řekni to předem.

## Jak vypadá hledání v praxi
1. **Obec → farnost.** Malé vesnice patřily k faře v sousední obci. Hledej obec v popisu svazku
   (`rodokmen archive search aron "Obec"`), ne jen v názvu a ne jen podle fary z pozdějšího zápisu: obec mohla mít vlastní matriku
   (filiální kostel, lokálie). Obec rozdělená mezi dvě fary má dvě řady knih, každou jen pro „svá“ čísla domů.
2. **Svazek podle roku a druhu.** Roky se překrývají: jedna kniha pro více obcí, zvláštní knihy pro jednotlivé.
   **Druhopisy** (pro děkanát nebo úřad, „T“ svazky v ZA Opava) mívají N, O a Z jednoho roku u sebe; hodí se, když originál chybí
   nebo je nečitelný.
3. **Rejstřík, pak kniha.** Nejdřív **souhrnný rejstřík** přes víc desetiletí nebo **samostatný svazek**, dovede rychle až do
   17. století. Bývá podle **německého pravopisu**: O a V hledej i pod W (Otava = Wotawa, Vávra = Wawra), J pod G (Jelínek = Gelinek), Š pod S a Sch (Šimek = Schimek).
   **Ověř, že písmeno v rejstříku vůbec je** (bývají vynechaná celá, třeba T–W), a čti i horní řádky stránky. Odkazuje-li
   rejstřík na stranu, kde zápis není, je údaj doložený jen rejstříkem.
   **Posun mezi stranou a snímkem nedomýšlej:** přečti „Pag./fol.“ na 2–3 snímcích a dopočítej, v knize se mění
   (`rodokmen image folio 14=5r 31=13v 52=24r 20r`, pro strany `--pagina`; z knihy, kterou už známe,
   `rodokmen image folio 200 --source zd-… --kind birth`). Starší rejstříky ukazují o 1–4 strany vedle, u **přefoliovaných** knih
   na původní ruční číslo listu (vpravo nahoře). Farní rejstřík bývá společný pro víc obcí a folio pak platí v knize té obce.
   **Matrika chybí?** Zápis v rejstříku dokládá datum, místo a otce; zapiš ho jako `probable` a matriku zkus později.
4. **Bez rejstříku listuj chronologicky**, pokud kniha není po vsích (níže): půl interval podle let na krajních snímcích.
   Knihy svázané z **ročních výtahů** (Extractus, Consignatio, 18. stol.) nemusí jít po sobě a ročníky chybí; rok bývá jen v nadpisu.
   **Nejisté datum:** nejdřív všechny možné roky v domovské farnosti, teprve pak okolní fary (skutečná chyba: „9?“ přečteno
   jako 97, sňatek byl doma o pět let dřív).
   **Rok nemusí končit tam, kde oddíl:** „Continuatio in pagina 145“ vede o desítky snímků dál, za jinou ves.
5. **Přečti celý zápis** i okolí (dvojčata, další děti stejných rodičů).
6. **Sňatek byl obvykle ve farnosti nevěsty**, pak zkus ženichovu. Ve křtu dítěte bývá (Praha ~1880–1890) připsané datum
   a místo sňatku rodičů, ověř ho v oddaných.
7. **Chybí v katolické matrice? Zkus evangelickou nebo židovskou.** Evangelické sbory (a. v. i h. v.) od 1781, jeden pro desítky
   obcí; v ARONu signatury „R …“, časté na Rychnovsku a Opočensku. Do roku asi 1849 zapisoval nekatolíky i katolický farář.
   **Po roce 1920 lidé z církve hromadně vystupovali.** U poznámky „bez vyznání“, „odpadl“ nebo když křty a úmrtí náhle mizí, zkus
   **civilní matriky** okresních úřadů (1920–1949) a matriky **Církve československé** (`archivy/portafontium.md`, `archivy/trebon.md`).
   **Smíšená manželství:** od 1868 synové po otci a dcery po matce, nedohodli-li se rodiče jinak; dřív při katolickém otci všechny děti katolické.

## Knihy řazené po vsích (časté 1784–1900, všechny archivy)
Každá ves má vlastní oddíl s vlastním stránkováním a roky běží jen uvnitř oddílu. Oddíly pokračují vzadu („ad pag. 70“, „vide
reliquos pag.“) nebo jsou až na konci knihy. Odhad snímku podle roku selže a „zápis tam není“ bývá omyl.
1. **Popis knihy první:** eBadatelna „Obecný popis“, MZA „Části matriky“, ARON „územní rozsah“, Porta fontium
   `rodokmen archive volume portafontium KNIHA`. Bývá neúplný a názvy zkomolené; úplný seznam vsí je v poli **Lokality**.
   Při přechodu vsi mezi farami hledej v obou.
2. **Rejstřík fary** uvádí ves (písmenem nebo „tom“ = kniha vsi) a **stranu uvnitř oddílu**: snímek ≈ začátek oddílu + strana/2.
   Klíč písmeno → ves zjistíš ze záhlaví stránek. Odkazy bývají na **přeškrtnutá stará čísla** a rok s listem posunutý o řádek.
   Na konci knih bývá ruční **rejstřík po obcích**.
3. **Mapa knihy:** horní pruhy každého 5.–30. snímku pod sebou:
   `rodokmen image book-map PORTÁL KNIHA OD DO KROK --out mapa.jpg` (jen prohlížeč = z uložených snímků obrazovky). Pak v plném
   rozlišení jen oddíl hledané vsi. Mapu zapiš do poznámky pramene.
4. **Montáž sloupců:** sloupec se jmény (aspoň 35 % šířky strany) ze 4–8 snímků vedle sebe (`rodokmen image book-map … OD DO 1
   --columns 4 --level 0 --box x0,y0,x1,y1 --out sloupce.jpg`), celý zápis čti jen u kandidátů. Vybledlé knihy čti po stranách.
5. **Pasti:** sňatek bývá v oddílu nevěsty, někde ženicha; starší knihy mají N, O a Z proložené. Než napíšeš „nenalezeno“,
   zmapuj **všechny** oddíly.
6. **Samostatné knihy vsí:** hledej i podle obce bydliště, ne jen fary. **„Nenalezeno“ platí jen pro knihu, která ves pokrývá.**

## Když se zápis nedaří přečíst
Je-li v přepisu „[…]“ zhruba každé páté slovo nebo nečteš jména a obce, najdi příčinu:
1. **Rozlišení.** Celou stranu nikdy nečti z jednoho obrázku, před čtením se zmenší. Čti výřezy (`rodokmen image crop`,
   `image verify`) po 3–5 řádcích, v prohlížeči až po přiblížení. Řádek písma pod ~25 px nečti, obrázek pořiď znovu v plném rozlišení.
2. **Kontrast:** vybledlé písmo, šedý mikrofilm, propiska 1945–1949, hnědý inkoust na šedém papíře:
   `rodokmen image crop … --contrast`. Bez něj **neprohlašuj stránku za prázdnou**. Na web dej kontrastní výřez a poznamenej to.
3. **Písmo a jazyk:** kurent nebo latinka; nejisté písmeno porovnej se stejným od téže ruky v jistém slově (K × B u příjmení
   rozhodlo K v „Kateřina“). Nejisté jméno nebo místo ověř v jiném zápisu téže osoby, než na něm něco postavíš.
4. **Kontext:** vsi panství, rejstřík knihy, sousední zápisy, u gruntovní knihy předchozí a další zápis téhož gruntu.
Když to nejde, řekni, co jsi přečetl, **proč zbytek ne** a **co pomůže** (plné rozlišení, obec, hledané jméno).

## Čtení písma
- **Rejstřík čti po sloupcích, ne celou dvoustranu naráz** (skutečná chyba: „v rejstříku není“, a bylo tam třikrát):
  `rodokmen image columns SNÍMEK.jpg --columns 4` (nebo `aron SVAZEK OD DO`; hranice sloupců `--columns 0.3,0.55,0.8`; jedna strana
  `--box 0,0,0.5,1`). **Negativní výsledek zapiš až po takovém čtení.** Údaj z rejstříku vždy ověř v matrice.
- Velká písmena v rejstřících 17. a 18. století řadí jména jinam: **Š jako „St“ / „Sſt“** (Sſtolba = Štolba), W místo V a O,
  C/K a G/K zaměněné.
- Do ~1780 latina nebo čeština, pak hodně němčina (kurent), od ~1860 často čeština.
- Johann/Joannes = Jan, Wenzel/Wenceslaus = Václav, Franz/Franciscus = František, Theresia = Terezie, Ludmilla = Lidmila,
  Dorothea = Dorota, Apollonia = Apolena, Georg/Georgius = Jiří, Matthias = Matěj, Adalbert = Vojtěch. Joannes není Joachim.
- Příjmení se píše foneticky (Kroupa/Kraupa), v němčině bez „-ová“ (Maria Novak = Marie Nováková). Hledej všechny varianty.
- Názvy obcí mívají staré tvary, třeba s „V“ („Volešnice“ = Olešnice). Německou obec ověř proti seznamu obcí okresu.
- Kurent: dlouhé „ſ“ vypadá jako „f“, „e“ jako „n“, koncové „k“ jako „r“ („-ek“ × „-er“), „Sch…“ jako „Deh…“.
  Slovo rozdělené přes konec řádku („Urlau-“ / „ber“) dočti na dalším.
- Daty bývají svátky: *feria 2da* = pondělí, neděle podle introitu (*Dominica Laetare* = 4. postní). Přesné datum dá
  liturgický kalendář pro daný rok.

### Slovníček (lat. / něm. → česky)
| výraz | význam |
|---|---|
| *natus / geboren*, *baptisatus / getauft* | narozen, pokřtěn |
| *copulati / getraut*, *sponsus / Bräutigam*, *sponsa / Braut* | oddáni, ženich, nevěsta |
| *mortuus, sepultus / gestorben, begraben* | zemřel, pohřben |
| *legitimus / ehelich*, *illegitimus / unehelich* | manželský, nemanželský |
| *viduus, vidua / Witwer, Witwe* | vdovec, vdova |
| *filius, filia / Sohn, Tochter* | syn, dcera |
| *patrini / Pathen*, *testes / Zeugen*, *obstetrix / Hebamme* | kmotři, svědci, porodní bába |
| *agricola, rusticus / Bauer* | sedlák, rolník |
| *Häusler*, *domunculus* | domkář |
| *Inwohner / inquilinus*, *podruh* | podruh (bydlel v cizím domě) |
| *Gärtner* (na vsi) | zahradník = malý usedlík, ne nutně pěstitel |
| *Inleute*, *Taglöhner* | podruzi, nádeníci |
| *Bürger*, *civis* | měšťan |
| *Schneider / sartor*, *Schuhmacher / sutor*, *Weber / textor*, *Schmied / faber*, *Müller / molitor* | krejčí, švec, tkadlec, kovář, mlynář |
| *N.* / *No.* / *Haus Nr.* | číslo domu (popisné) |
| *ex*, *aus*, *von* | z (obce) |
| *Lungensucht*, *Abzehrung* | souchotiny (TBC) |
| *Cholera*, *Blattern* | cholera, neštovice |
| *Fraisen* | křeče (časté u kojenců) |
| *avus, avia / Großvater, Großmutter* | děd, babička |
| *nepos / Enkel, Neffe* | vnuk i synovec (podle souvislosti) |
| *maritus, uxor / Ehemann, Ehefrau* | manžel, manželka |
| *gener / Schwiegersohn*, *nurus / Schwiegertochter* | zeť, snacha |
| *socer / Schwiegervater* | tchán |
| *vitricus / Stiefvater*, *noverca / Stiefmutter*, *privignus / Stiefsohn* | otčím, macecha, nevlastní syn |
| *tutor, curator / Vormund*, *orphanus / Waise* | poručník, sirotek |
| *gemelli / Zwillinge* | dvojčata |
| *posthumus / nachgeboren* | pohrobek (narozen po otcově smrti) |
| *expositus, inventus / Findelkind* | nalezenec |
| *spurius* | nemanželský (hanlivě) |
| *legitimatus per subsequens matrimonium / legitimiert durch nachfolgende Ehe* | legitimován následným sňatkem rodičů |
| *parvulus*, *infans / Kind* | nemluvně, dítě |
| *in periculo mortis baptizatus / nottgetauft*, *mortuus natus / totgeboren* | pokřtěn z nouze, mrtvě narozený |
| *proclamationes, banna / Aufgebot* | ohlášky |
| *consanguinitas*, *dispensatio / Dispens*, *Konsens* | pokrevní příbuzenství, dispens (od překážky sňatku), povolení k sňatku |
| *provisus sacramentis / versehen* | zaopatřen (svátostmi před smrtí) |
| *Ausgedinger, Auszügler* | výměnkář (předal grunt, žije na výměnku) |
| *colonus* | sedlák |
| *casarius / Chalupner* | chalupník (menší usedlost s polem) |
| *servus, famulus / Knecht*, *ancilla / Magd* | čeledín, děvečka |
| *subditus / Untertan*, *dominium / Herrschaft*, *judex / Richter* | poddaný, panství, rychtář |
| *miles / Soldat*, *miles emeritus / Invalide* | voják, vysloužilec |
| *ludimagister / Schullehrer*, *aedituus / Mesner* | učitel, kostelník |
| *Grund*, *Kaufbrief*, *Waisenbuch*, *Heiratsvertrag*, *Verlassenschaft* | grunt (usedlost), trhová smlouva, sirotčí kniha, svatební smlouva, pozůstalost |
| *Heimatrecht, Heimatschein*, *Entlassungsschein* | domovské právo, domovský list; výhostní list (propuštění z poddanství) |
| *vulgo / genannt*, *olim / ehemals* | řečený (jméno po chalupě), dříve |
| *quondam (q.) / weiland, verstorben*, *hujas / hiesig* | nebožtík (zesnulý), zdejší |
| *annorum 40 / alt 40 J.*, *eodem*, *ut supra (u. s.)*, *anno currente* | 40 let, téhož dne, jako výše, letošního roku |
| *7bris, 8bris, 9bris, Xbris* | září, říjen, listopad, prosinec (ne 7.–10. měsíc!) |
| *febris*, *hydrops / Wassersucht*, *apoplexia / Schlagfluss*, *marasmus senilis / Altersschwäche* | horečka, vodnatelnost, mrtvice, sešlost věkem |
| *dysenteria / Ruhr*, *typhus / Nervenfieber*, *angina, diphtheria / Halsbräune* | úplavice, tyfus, záškrt |
| *morbilli / Masern*, *pertussis / Keuchhusten*, *partus / Kindbett*, *submersus / ertrunken* | spalničky, černý kašel, šestinedělí, utonul |
| *obiit, denatus* | zemřel |
| *phthisis, tabes*, *variolae*, *convulsiones* | souchotiny, neštovice, křeče (u dětí „psotník“) |
| *confirmatus* | biřmován |
| *A.C. / Augsburger*, *H.C. / Helvetisch*, *acatholicus*, *Judaeus*, *conversus* | luterán, kalvinista (evangelík a. v. / h. v.), nekatolík, Žid, konvertita |
| *lanio*, *pistor*, *braxator*, *caupo* | řezník, pekař, sládek, hostinský |
| *figulus*, *faber lignarius*, *murarius* | hrnčíř, tesař, zedník |
| *opilio*, *pastor*, *venator* | ovčák, **pastýř** (ne farář!), myslivec |
| *mendicus*, *testamentum*, *mane / vespere* | žebrák, závěť, ráno / večer |

## Odhad roků
- Věk při úmrtí/sňatku je často zaokrouhlený o ±2–5 let. Uváděj „asi 1756“ a hledej křest v širším okně.
  I přesné datum narození v oddacím zápisu mívá špatný měsíc: když křest v něm není, projdi celý rok ±1 a farnost
  matky (dítě se často narodilo u jejích rodičů).
- Nevěsta mívala 18–28, ženich 22–32; děti po 1,5–3 letech.
- „Vdovec“ u ženicha = hledej první manželství a děti z něj.

## Jistota údajů
| jistota | kdy |
|---|---|
| `documented` | přečteno přímo na snímku zápisu, který osobu jednoznačně identifikuje |
| `probable` | silná shoda (jméno, doba, místo, dům, řemeslo), ale bez přímého zápisu, nebo jen rejstřík a opis; vždy důvod |
| `family` | od rodiny nebo z rodinného dokumentu |
| `foreign_tree` | jen z cizího stromu |
| `disputed` | doklady si odporují |
| `disproved` | vyvráceno; záznam zůstává, ať se omyl nevrátí |

Druhá osa je, kdo to věděl: `information` u persony je `primary`, když údaj hlásil svědek události (narození ve křtu),
`secondary`, když je z doslechu (rok narození v úmrtním zápisu).

## Typické pasti (ze skutečného výzkumu)
- **„R. l.“ a „Kř. l.“ s datem** na okraji křtu znamená vydaný rodný nebo křestní list, ne úmrtí.
- **Příjmení rodu se mohlo úředně změnit**. „Vide …“ v rejstříku nebo na okraji ukáže starší
  podobu; starší generace hledej pod ní.
- **Věk na náhrobku** bývá o rok i víc vedle. Není-li úmrtí v tom roce, projdi okolní.
- Kdo zemřel v nemocnici, je v matrice města s nemocnicí, ne doma.
- Písař spletl jméno dědečka: rozhodne více zápisů téže rodiny.
- Dítě pokřtěné jinak, než jak ho rodina volala, třeba po zemřelém sourozenci. V rejstříku hledej **všechny děti rodičů**
  (podle příjmení a domu). Křestní jméno opravené v matrice bývá v rejstříku v původní podobě.
- Sňatek těsně před porodem nebo po něm není chyba.
- Nemanželské dítě nese příjmení matky; otec chybí nebo je dopsaný později (legitimace na okraji).
- Stejný předek dvakrát v rodokmenu je v datech jedna osoba, `lineage` jí dá víc čísel.
- Oddací zápis uvádí „narozen dle mat. IV f. 149“: podle folia najdeš křest jedním stažením.
- Výřez dělej na **čtený zápis** (případně s hlavičkou sloupců), ne na celou dvoustranu.
