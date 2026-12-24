# Bezpečnost a soukromí

*[English below](#security-and-privacy)*

Avitus pracuje s údaji o rodinách. Když je někde ukáže, i když nemá, je to nejvážnější chyba, jakou může mít.

## Kam to nahlásit

Napiš **soukromě** autorovi, kontakt je na <https://www.anarchangel.cz>. Nezakládej issue ani pull request, ty jsou
veřejné.

Do zprávy napiš:

- co jsi udělal(a) a kde se údaj objevil,
- jaký druh údaje to byl, třeba „datum narození žijícího člověka“. **Samotný údaj neposílej**, stačí vymyšlený příklad,
- co vypíše `avitus --text version`.

Avitus vzniká ve volném čase, takže odpověď nemusí přijít hned. Opravuje se jen nejnovější verze.

## Co sem patří

- údaj žijícího člověka na rodinném webu, v exportu GEDCOM nebo jinde, kde měl být skrytý,
- soubor ze složky `soukrome/` nebo `pracovni/`, který se dostal do gitu nebo na web,
- heslo nebo přihlášení k archivu ve výpisu, v záznamu nebo v uložených datech,
- cizí soubor nebo stránka, která aplikaci donutí spustit příkaz nebo zapsat mimo složku projektu.

Citlivou větu ve volném textu aplikace nepozná. To je známé omezení, viz [Soukromí](README.md#soukromí).

## Když už je údaj venku

- **Na tvém webu:** stáhni web nebo stránku hned, opravu řeš potom.
- **V issue:** úprava textu nestačí, starší znění zůstane vidět v historii. Napiš autorovi, ať issue smaže.
- **V gitu:** smazání souboru nestačí, zůstává v historii. Repozitář nejdřív přepni na soukromý.

---

# Security and privacy

Avitus works with family data. Showing it where it shouldn't is the most serious bug it can have.

## How to report

Write to the author **privately**, the contact is at <https://www.anarchangel.cz>. Don't open an issue or a pull request,
they are public.

Include:

- what you did and where the detail appeared,
- what kind of detail it was, for example "the birth date of a living person". **Don't send the detail itself**, a made-up
  example is enough,
- the output of `avitus --text version`.

Avitus is made in spare time, so an answer may take a while. Only the latest version gets fixes.

## What belongs here

- a detail of a living person on the family website, in a GEDCOM export or anywhere else it should have been hidden,
- a file from the folder `soukrome/` or `pracovni/` that got into git or onto the website,
- a password or a login to an archive in output, in a log or in stored data,
- a file or page from elsewhere that makes the application run a command or write outside the project folder.

The application can't recognise a sensitive sentence in free text. That is a known limitation, see
[Privacy](README_EN.md#privacy).

## When the data is already out

- **On your website:** take the site or the page down first, fix the cause later.
- **In an issue:** editing the text is not enough, older versions stay visible in its history. Ask the author to delete the
  issue.
- **In git:** deleting the file is not enough, it stays in the history. Make the repository private first.
