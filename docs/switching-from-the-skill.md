# Switching from the original skill to Avitus

Do you keep your family tree with the skill by Jindřich Šaršon (<https://github.com/sarsonj/rodokmen-skill>)? Avitus takes over
the whole project with one command. It only reads the old project and changes or deletes nothing in it.

Tried with version 0.12.3; the format of the data is the same in 0.13.1. It is fine if you kept your data a little differently:
unknown fields are skipped and all the files are copied. If something cannot be read, you are told before anything is written.

## Steps

1. **Update the old project** with the original skill: open it in Claude Code and write "aktualizuj projekt rodokmenu" (update
   the project). The transfer needs the tool `tools/ged_export.py`, which older projects lack.
2. **Install Avitus** by the [README](../README_EN.md). If you have it, run `uv tool upgrade avitus`.
3. **Create a new empty project beside the old one** and go there:

   ```sh
   avitus init ~/rodokmen-avitus --name "Rodokmen Vránových"
   ```

   ```sh
   cd ~/rodokmen-avitus
   ```

4. **Transfer the old project**; the path to its folder goes last:

   ```sh
   avitus --text import skill ~/rodokmen
   ```

5. **Read the output.** For each kind of data it says how much there was and how much there is now. What differs or could not
   be transferred is listed below. Then run the check:

   ```sh
   avitus --text check
   ```

6. **Turn the old skill off** in Claude Code (`/plugin`): both have the same name and would get mixed up. Then open the new folder
   in Claude Code and write that you want to continue.

Keep the old folder until you are sure you have everything.

## What is transferred

- **People** — names, dates, places, relations, notes, relatives outside the direct line and the MyHeritage numbers. The original
  wording of every fact stays with the person as a working note.
- **Records** — volumes and archives, links to the scans, transcripts, translations, summaries, crops and frames.
- **Research** — the diary, questions and hypotheses, requests to archives, what the family told.
- **Texts of the website** — title, introduction, the family story and curiosities. Links to people lead to the new pages.
- **Map** — villages with their coordinates.
- **Files** — everything in `data/`, `dokumenty/`, `vyrezy/` and `zdroje/` is also copied to `dokumenty/stary-projekt/`.

The folder `pracovni/`, the tools, the old website and its login question stay in the old project.

## What will be different

- **A fact has a certainty, not a person.** The old project marked a whole person as documented (`doc`). Avitus keeps as documented
  only what one of the person's records is about: a birth by a baptism of the same year, a wedding by its record, parents by
  the child's baptism. The other facts of such a person are "probable" until you assign a record to them.
- **Who is who in a record** is told by the year and the kinship. The others are only mentioned, such as grandparents at a baptism.
- **The website is checked more strictly.** If a text names a living person, Avitus does not publish the website and says where.
  Crops of records younger than 100 years do not go to the website by themselves.
- **`avitus check` starts with quite a few warnings**, such as stories without sources. They are not errors of the transfer.

## I only have a tree on MyHeritage

You need no old project. Export the tree to GEDCOM on MyHeritage, save the file in the `dokumenty/` folder of a new project and say who
you are in it:

```sh
avitus --text import gedcom dokumenty/strom.ged --own "Petr Vrána 1980"
```

## If something goes wrong

- **`tools/ged_export.py` is missing** — go back to step 1.
- **The project cannot be read, or the export failed** — run `python3 -I tools/kontrola.py` in the old project and fix what it reports.
- **The transfer was not finished** — the old project is unchanged. Create another empty project and try again.
- **Anything else** — write the text of the error to [Issues](https://github.com/anarchangeldev/avitus/issues), without names and
  family data.
