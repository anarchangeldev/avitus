# How to contribute

*[Česky](CONTRIBUTING.md)*

Thank you for wanting to help. Reports, ideas and experience with archives need no programming, just
[open an issue](https://github.com/anarchangeldev/avitus/issues/new/choose) (a report on GitHub, you need a free account).
The rest of this page is mainly for people who want to change the code.

## Don't send data of living people or whole family trees

Everything on GitHub is public and its history is hard to erase. This goes for issues, pictures, tests and code:

- no details of living people, not even your own,
- no project folder, `data/`, GEDCOM export or backup,
- screenshots only without names, folder paths and logins,
- a made-up family instead of a real one. The Vránas of Dolany from the [README](README_EN.md#your-first-person) will do.

Did you find a place where Avitus itself reveals such data? Write privately, see [SECURITY.md](SECURITY.md).

## Before you write code

Open an issue and describe what you want to change, so that we agree before you spend an evening on it. A typo or a small
fix doesn't need one.

## Setup

You need git, [uv](https://docs.astral.sh/uv/) and, for the family website, [Node](https://nodejs.org) 22.18 or newer.

```sh
git clone https://github.com/anarchangeldev/avitus
cd avitus
uv sync
npm ci --prefix src/rodokmen/webapp
```

It works without Node too, the website tests are then skipped. Run your working copy with `uv run avitus`. Try it on
a project with a made-up family, not on your own tree.

## Test first

1. Write a test that shows the bug or the new behaviour, and run it. It must fail.
2. Change the code so that it passes.
3. Run everything:

```sh
uv run pytest -q -n auto
uv run ruff check .
uv run ruff format --check .
uv run pyright
npm test --prefix src/rodokmen/webapp
```

GitHub runs the same for every pull request. The tests don't touch the network, the answers of the archives are prepared in
`tests/archives`.

## Conventions

- Messages, help and guides are in Czech, names in the code and comments in English.
- One pull request solves one thing and says why it is needed.
- The author tries a finished pull request out, merges it and releases it with the next version. When only a part fits, the
  author says what to change, or takes that part over with credit to you and closes the pull request with an explanation.
- Only commands write to `data/`. Always discuss a change of the data format in an issue first.
- List whatever you took from elsewhere in [NOTICE.md](NOTICE.md), with its license.
- Did Claude or another AI help you? That's fine, say so and read the change yourself before you send it.

## Rights to your contribution

Avitus is free for noncommercial use, and whoever earns money with it needs the author's permission (see
[License](README_EN.md#license)). To keep that possible with your code or text included, contributions come with these terms:

- **You keep your rights.** You can go on doing whatever you like with your contribution.
- **You allow the author of Avitus** (named in [LICENSE](LICENSE)) to use, change and share the contribution as part of Avitus, free of
  charge, permanently and worldwide: under today's PolyForm Noncommercial 1.0.0 license and under a paid commercial license.
- **You confirm that you have the right to do so:** the contribution is yours, or you name the source of the parts you took
  and a license that allows it.

You agree by ticking the box in the pull request, we can't take the change without it. Bug reports and ideas are not
affected.

## The calendar of history

Is a plague, a town fire or a change that shook the registers missing? The calendar is one file,
[udalosti.toml](src/rodokmen/skill/reference/udalosti.toml), and its header explains every field (in Czech). No coding is
needed, just send the event in an issue:

- the year or years, what happened and where (land, region, district or village),
- whether it is a milestone, a curiosity, or only a help for the search,
- a link to the source. We don't take an event without one.

Events of a single family don't belong here. Put them into `udalosti.toml` in the folder of your project, where they stay
with you.

## Respect for the archives

Archives put registers online for free. We must not slow them down or get anyone blocked.

- Reach an archive only through `avitus archive` and `avitus brake`, which keep the pace. This applies to trying things out
  as well.
- Don't work around the brake, the pause after a refusal, a login or a picture check. We won't accept such a change.
- No downloads of whole books and no loops over scans.
- What an archive's terms forbid to programs or to AI is not read by a program.

### A new archive

Start with the [New archive](https://github.com/anarchangeldev/avitus/issues/new/choose) form. If you want to write the
code too:

1. Read the archive's terms and put a link to them in the issue.
2. The rules of the site and its pace belong in `src/rodokmen/net/archives.toml`.
3. If a program may read the site, add a module to `src/rodokmen/archives/`. The shared parts are in `base.py`, and
   `anno.py` can serve as an example. If only a browser may, a guide is enough.
4. The guide for Claude belongs in `src/rodokmen/skill/reference/archivy/`.
5. For the test, save a small answer of the archive without personal data.
