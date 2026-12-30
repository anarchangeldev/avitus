<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-en-dark.svg">
    <img alt="Avitus: finds ancestors in Czech parish registers and keeps evidence for every fact" src="assets/banner-en-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/anarchangeldev/avitus/actions/workflows/testy.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/anarchangeldev/avitus/testy.yml?branch=main&style=flat-square&label=tests"></a>
  <a href="LICENSE"><img alt="License: PolyForm Noncommercial" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial-a9321d?style=flat-square"></a>
  <a href="https://www.python.org/"><img alt="Python 3.13+" src="https://img.shields.io/badge/python-3.13%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="#what-you-need"><img alt="macOS and Windows" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-18203a?style=flat-square"></a>
  <a href="#working-with-claude"><img alt="Works with Claude" src="https://img.shields.io/badge/works%20with-Claude-855300?style=flat-square&logo=anthropic&logoColor=white"></a>
  <a href="#privacy"><img alt="Data on your computer" src="https://img.shields.io/badge/data-on%20your%20computer-26663f?style=flat-square"></a>
</p>

<p align="center">
  <a href="#install"><b>Install</b></a> · <a href="#your-first-person">First person</a> · <a href="#respect-for-the-archives">Archives</a> · <a href="#family-website">Family website</a> · <a href="#privacy">Privacy</a> · <a href="docs/prikazy.md">Commands (Czech)</a> · <a href="README.md">Česky</a>
</p>

**Avitus** (Latin for *of one's ancestors, inherited*; formerly Matrikář) helps people who search for their ancestors in
Czech parish registers and want to keep their findings in order. You tell Claude what your family knows. It searches,
reads the old entries, records them with their sources and finally builds a family website. You don't need to know how
to program.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/postup-en-dark.svg">
    <img alt="From memories through registers to a documented tree and a family website" src="assets/postup-en-light.svg" width="100%">
  </picture>
</p>

> **The application speaks Czech.** Its messages, Claude's instructions and the finished website are in Czech; this page is
> a translation of the main [Czech README](README.md).
>
> Avitus is young. It has been tried on macOS and on one real family tree, on Windows only briefly, and it is
> still changing. The command in the terminal is `avitus`. Messages and guides also say `rodokmen` (*family tree*),
> which does the same.

## What it does

- **Keeps the evidence.** Every fact shows which entry it comes from and how certain it is: documented, probable, from the
  family, from somebody else's tree. Two different years of birth are not overwritten, they stay side by side.
- **Searches archives** without overloading them. Some sites are read by a command, others only in your browser.
- **Remembers searches, even the unsuccessful ones.** A year from now you will know which books were searched, and how
  thoroughly.
- **Helps with reading:** crops of entries, stronger contrast for faded ink, indexes column by column, a map of a book by
  village.
- **Exchanges data** with Gramps, MyHeritage and others (GEDCOM).
- **Builds a family website** with a fan chart, a tree, a map and stories.

What it can't do: read without mistakes. Old handwriting is hard and Claude gets it wrong at times. That is why it should
show you doubtful places together with the crop.

<p align="center">
  <img alt="Home page of a family website with a line of ancestors from 1850 to today" src="assets/web-uvod.png" width="49%">
  <img alt="River of time: families as coloured streams that marriages join" src="assets/web-reka.png" width="49%">
  <img alt="Family map: a landscape with the villages of the ancestors and a line joining them" src="assets/web-mapa.jpg" width="98%">
</p>
<p align="center"><sub>The family website made from the findings. The family in the pictures is invented. Map data: © OpenStreetMap, ČÚZK, Copernicus, ESA.</sub></p>

## What it stands on

**Genealogical practice.** The data model draws on GENTECH and GEDCOM X, the evaluation of sources on Evidence Explained and
the Genealogical Proof Standard. Three things are kept apart:

1. **the record**: what the register really says,
2. **the persona**: who is mentioned in the record,
3. **the identification**: the conclusion that the person mentioned is your ancestor, and how certain it is.

If an identification turns out to be wrong, it is taken back and the record stays as it was.

**One source of truth.** Every fact is stored once, in the folder `data/`, and everything else only refers to it. The person's
page, the tree, the map, the website and the GEDCOM export are built from the same data, so they can't drift apart.

## What you need

- a computer with **macOS**, or **Windows** 10 or 11. Windows is new and has been tried only briefly; what does not work
  there yet is [below](#windows). **Linux** should work, the automatic tests pass on it,
- **Claude Code** and an account that includes it: <https://code.claude.com/docs>,
- **git**, which remembers the history of changes, and **uv**, which installs the application together with Python,
- for the family website also **Node** 22.18 or newer: <https://nodejs.org>,
- for archives that are read only in a browser, **Chrome** with the Claude in Chrome extension.

## Install

### macOS

Open the Terminal application. Paste each line separately and confirm it with Enter.

1. Git. If it is missing, the system offers to install it; accept:

   ```sh
   git --version
   ```

2. The uv program (its own guide: <https://docs.astral.sh/uv/>). Then close Terminal and open it again:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

3. Avitus:

   ```sh
   uv tool install git+https://github.com/anarchangeldev/avitus
   ```

   If uv says that the folder with programs is not on your PATH, run `uv tool update-shell` and open Terminal again.

4. Check that nothing is missing:

   ```sh
   avitus --text doctor
   ```

   Each line starts with `ok`, `warn` or `error`. The line about the project says there is none yet. That is fine, you will
   create it in a moment.

### Windows

**The easiest way is to leave it to Claude.** Install the Claude application (<https://claude.com/download>), make an empty
folder for the family tree, open it in the Code part, paste this text and confirm what Claude asks for:

```text
Install Avitus for me by the README at https://github.com/anarchangeldev/avitus. Check whether I have Git, uv and Node
and install what is missing with winget. Nothing of Avitus may be in AppData, or it would work only in the Claude
application: set UV_TOOL_DIR=C:\uv\tools and UV_PYTHON_INSTALL_DIR=C:\uv\python permanently, install with
--managed-python and run uv tool update-shell. Then check avitus --text doctor and create the project and a git
repository in this folder. Ask me for the name of the family tree and for my name and e-mail for git.
```

Then you can go straight to [your first person](#your-first-person). It was tried on a computer that had Git, uv and Node
already. If Claude gets stuck on one of them, install it by hand as in step 1.

**By hand:** open **PowerShell** from the Start menu.

1. Git, uv and Node (only for the family website). If winget asks about terms, type `Y`, and confirm the administrator
   window. Then close PowerShell and open it again:

   ```powershell
   winget install -e --id Git.Git
   winget install -e --id astral-sh.uv
   winget install -e --id OpenJS.NodeJS.LTS
   ```

2. Avitus:

   ```powershell
   uv tool install git+https://github.com/anarchangeldev/avitus
   ```

   If uv says that the folder with programs is not on your PATH, run `uv tool update-shell` and open PowerShell again.

3. Check that nothing is missing:

   ```powershell
   avitus --text doctor
   ```

   The line about the project says there is none yet. That is fine.

4. Claude Code, by its own guide: <https://code.claude.com/docs>.

Type the commands of the next parts into PowerShell, they are the same.

When you pass the output on in Windows PowerShell 5.1 (`| Select-String`, `>`), Czech letters break. Run this in the
window first:

```powershell
[Console]::OutputEncoding = [Text.Encoding]::UTF8
```

Two things do not work on Windows yet: converting HEIC photos from an iPhone for the website (save them as JPEG), and
saving images of the Prague City Archives and the Opava archive straight from Chrome (Claude reads them from a
screenshot there).

### A new version

`uv tool upgrade avitus` installs a new version. Then run `avitus skill install` in the project folder, so that Claude
gets the new instructions too.

## Create a project

A project is an ordinary folder that holds the whole family tree.

```sh
avitus --text init Rodokmen --name "Rodokmen Vránových"
cd Rodokmen
git init
git add .
git commit -m "First commit"
```

If git asks who you are, enter your name and e-mail with the commands it prints and repeat the last line.

You get the folder `data/` (the tree), `soukrome/` (private: what must never go out, not even to git), the settings
`rodokmen.toml` and the instructions for Claude, with a guard that keeps it from the archive sites except through the
brake. Don't edit files in `data/` by hand, the application writes them.

## Your first person

Start Claude in the project folder (in the Claude application, open the folder in the Code part):

```sh
claude
```

and write for example:

> I want to start my family tree. I am Petr Vrána, my father Karel was born around 1921 in Dolany and was a joiner.

Claude should ask about parents, grandparents and the papers you have at home, and record everything as a family story. You
can look at what the tree knows at any time:

```sh
avitus --text status
avitus --text person find "Karel Vrána"
avitus --text person show os-0001
```

The application assigns numbers such as `os-0001`. How to do the same by hand, without Claude, is in the
[Czech README](README.md#první-osoba).

## Working with Claude

- **Family first, registers second.** Ask your oldest relatives while you can. Put birth certificates, death notices and
  photos in the folder `dokumenty/`.
- **Start from the most recent event:** death, then marriage, and only then baptism. Recent entries are not online yet; the
  registry office may issue them to you. Claude collects such cases in a list of requests and never sends anything itself.
- **You decide** doubtful readings, consent to an archive's terms and what may go out. Logging in, paying and picture
  checks (CAPTCHA) are always yours to do.
- **At the end of a round** Claude runs a check (`avitus check`) and saves the changes to git. Next time just write
  "continue with the family tree".
- Working with Claude uses up the limit of your account. Have large searches described to you first.

All commands are described in [docs/prikazy.md](docs/prikazy.md) (Czech) and in `avitus --help`.

## Respect for the archives

Archives put registers online for free and their servers are not limitless. Whoever asks too quickly gets blocked,
sometimes with the whole household.

- The application waits between requests and stops for a while after a refusal. Don't work around it, not even from another
  network.
- **We don't support working around it.** We want to be respectful to the archives. The brake can be avoided technically,
  for example by a script of your own, but whoever does so acts at their own risk. We don't help with such use and don't
  accept changes that make it easier.
- Download only the pages you really read, never whole books.
- **An archive's terms apply to you too.** Some archives restrict downloads by programs or the use of artificial
  intelligence. Those are read only in a browser and only if you decide so. `avitus --text archive list` prints what the
  application knows about each site. Terms change, so read them on the archive's website; the application gives you no
  permission.

## Other programs (GEDCOM)

```sh
avitus --text export gedcom
```

creates `pracovni/rodokmen.zip`, which Gramps, for example, can open. Living and recently deceased people appear in it only
as "Žijící osoba" (living person) or "Chráněná osoba" (protected person). Pictures reach MyHeritage only through the Family
Tree Builder program:

```sh
avitus --text export gedcom --target ftb
```

**Do you have your own tree, for example on MyHeritage?** Export it to GEDCOM, save the file in the `dokumenty/` folder of
a new project and say who you are in it:

```sh
avitus --text import gedcom dokumenty/strom.ged --own "Petr Vrána 1980"
```

It creates everybody in the tree with their parents, weddings and other facts, and makes you the root person. The facts
count as told by the family until you prove them in the parish registers. Of people who may be living it takes only the
name and the year of birth.

**Do you keep your tree with the skill by Jindřich Šaršon?** Avitus takes over the whole project with its records, crops, diary
and stories: [how to switch](docs/switching-from-the-skill.md).

The same command without `--own` loads somebody else's tree. It serves as a lead and does not count as evidence.

## Family website

Set whose ancestors are counted and what the website is called:

```bash
avitus setup --root os-0001 --title "Rodokmen Vránových"
```

Then build the website and look at it. The first time takes longer, because parts are being downloaded:

```sh
avitus --text web build
avitus --text web preview --level vse
```

Open the address the command prints. Only you can see the website, on your own computer. Press Ctrl+C to stop it.

Publishing on the internet (`avitus web deploy`) is not for everyone yet: it needs your own server with a login service,
which is not part of the application.

## Privacy

- The tree lies on your computer. What Claude reads is processed by Anthropic under the terms of your account, including
  family data and photos you show it.
- Record only what is necessary about living people, and ask them. The application hides their details on the website and in
  exports, but it won't recognise a sensitive sentence in a text for you.
- If you want a backup on GitHub, create a **private** repository. The folders `soukrome/` and `pracovni/` are not saved to
  git, back them up in another way.

## How to contribute

You can help without programming. Most things start with
[a report on GitHub](https://github.com/anarchangeldev/avitus/issues/new/choose) (an issue): you choose what it is about
and fill in a few boxes, in Czech or English. You need an account, which is free.

- **Something doesn't work.** Write which step failed, what happened and what should have happened. The error message from
  Terminal helps too.
- **Something is missing.** Describe the problem you met in your research. You don't need to know how to program it.
- **You know an archive Avitus doesn't.** Send the address of the website, what it holds and what its terms say.
- **Claude misread a record.** Write what it really says and what Claude read, and add a link to the scan in the archive.
  Such mistakes help improve the reading guides.
- **You want to change the code or a guide.** See [CONTRIBUTING_EN.md](CONTRIBUTING_EN.md).

**Reports are public. Don't send details of living people or a whole family tree**, use made-up names instead. If Avitus
showed something it should have hidden, write privately, see [SECURITY.md](SECURITY.md#security-and-privacy).

## License

You may use, change and share the application **free of charge for noncommercial purposes** under
[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0). In plain words: free for you and
your family, and if you earn money with it, for example by paid genealogy research, get in touch with me first. My contact
is at <https://www.anarchangel.cz>.

## Origin

The idea of guiding a person through a family tree with Claude, and a large part of the instructions, come from the skill by
Jindřich Šaršon: <https://github.com/sarsonj/rodokmen-skill>. Avitus would not exist without it. Thank you!

Thanks to the GitHub user [panpropiska-svg](https://github.com/panpropiska-svg) for the sample that brought history to the
Journey through time (which ancestors were alive then) and for the Pilsen events in the calendar.

Avitus builds on the skill and goes its own way. What we added, and why:

- **A model based on genealogical standards** (GENTECH, GEDCOM X, Evidence Explained, Genealogical Proof Standard). The
  record, the persona and the conclusion are kept apart, so you can always see what the register says and what is our
  judgement. A mistake can be taken back.
- **One source of truth.** Correct a fact in one place and it changes everywhere: on the person's page, in the tree, on the
  map and in the export.
- **The application guards the data, not human attention.** Everything is written by a command that refuses an incomplete
  finding or a reference to somebody who doesn't exist. A check points out missing evidence and contradictions.
- **A memory for searches.** Each one records which images and years were covered, and how thoroughly. Nothing is searched
  twice.
- **Shorter instructions for Claude.** Whatever can be computed or verified is done by a command, which leaves Claude more
  room for reading and reasoning.
- **A new family website** with a tree, a river of time and a 3D map.

If you want the simplest start, have a look at the original skill too.

The parts taken from it are under the MIT license, its text is in
[src/rodokmen/skill/LICENSE](src/rodokmen/skill/LICENSE).
