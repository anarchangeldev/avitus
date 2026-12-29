"""The website of the sample family, written down from the same table and entities by hand: what the pages are built
and tried over before the real export exists, and what the export should roughly come to."""

from datetime import date

from rodokmen.labels import czech
from rodokmen.model.dates_cs import parse_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    RecordKind,
    Sex,
    SiteTextKey,
)
from rodokmen.model.family import Article, Note, SiteText
from rodokmen.model.ids import ArticleId, MediaId, RecordId, RelationshipId
from rodokmen.model.text import mark_targets
from rodokmen.queries.calendar import calendar
from rodokmen.queries.homes import Homes
from rodokmen.site.model import (
    ANONYMOUS,
    ArticlePage,
    CitedSource,
    CoupleView,
    Edition,
    FactRow,
    FamilyPage,
    Html,
    LinePage,
    MapEvent,
    MapGroup,
    MapPartner,
    MapPlace,
    NewsItem,
    NewsKind,
    OtherValue,
    PersonLink,
    PersonPage,
    SiteData,
    SiteInfo,
    Slot,
    SourceLabel,
    Spot,
    Stats,
    StoryPlace,
    TimesRow,
    Tree,
    TreeCouple,
    TreeParent,
    TreePerson,
    TreeRelation,
)
from rodokmen.site.times import lived_through, milestones
from tests.site.family import (
    COUPLES,
    OTHER_FATHER,
    PEOPLE,
    PERSON_MEDIA,
    PLACES,
    ROOT,
    SURNAMES,
    Pair,
    couple_children,
    couple_id,
    line_of,
    numbers,
    pedigree,
    pid,
    siblings,
    surname_of,
)
from tests.site.site_research import ResearchSample

RELEASE = "20261222T181800Z"
BUILT = date(2026, 12, 22)
UNKNOWN_YET = "zatím nevíme"
COLORS = ("#EFB45F", "#F09A78", "#E58AA6", "#B99AE0", "#86B8E8", "#6FCBB9", "#9CD17A", "#D3D46A")


def sample_site(edition: Edition) -> SiteData:
    return _Builder(edition).site()


class _Builder(ResearchSample):
    def site(self) -> SiteData:
        return SiteData(
            format=1,
            edition=self.edition,
            release=RELEASE,
            built=BUILT,
            site=self.info(),
            persons=tuple(self.page(n) for n in self.shown),
            families=tuple(self.family(n, c) for n, c in COUPLES.items() if self.has_family(c)),
            lines=tuple(self.line(n) for n, f in SURNAMES.items() if f.head is not None),
            ancestors=self.slots(ROOT),
            tree=self.tree(),
            places=tuple(self.place(n) for n in PLACES),
            events=self.events(),
            articles=tuple(self.article(a) for a in self.all(Article) if a.public),
            news=self.news(),
            stats=self.stats(),
            history=milestones(calendar()),
            media=tuple(self.media()) if self.full else (),
            questions=tuple(self.question(q) for q in self.open_questions()) if self.full else (),
            research=self.research() if self.full else None,
        )

    def info(self) -> SiteInfo:
        texts = {t.key: t for t in self.all(SiteText)}
        intro = texts[SiteTextKey.INTRO]
        return SiteInfo(
            title="Rodokmen z Testova",
            description="Vymyšlená rodina pro zkoušení webu",
            contact="Správce",
            intro_title=intro.title or "",
            intro="".join(self.paragraph(p) for p in intro.paragraphs),
            intro_image=intro.media if self.full else None,
            footer="".join(self.paragraph(p) for p in texts[SiteTextKey.FOOTER].paragraphs),
        )

    # ------------------------------------------------------------ people

    def slots(self, root: int) -> tuple[Slot, ...]:
        return tuple(self.slot(number, n) for number, n in pedigree(root).items())

    def slot(self, number: int, n: int) -> Slot:
        return Slot(number=number, person=self.link(n), certainty=PEOPLE[n].certainty, line=line_of(n))

    def page(self, n: int) -> PersonPage:
        who = PEOPLE[n]
        dead = not who.private
        about = pid(n)
        notes = [x for x in self.all(Note) if x.public and about in x.about]
        return PersonPage(
            id=about,
            name=who.name,
            surname_unknown=not who.surname,
            sex=who.sex,
            years=who.years if dead else "",
            living=who.private,
            line=line_of(n),
            certainty=who.certainty,
            also=numbers(n)[1:],
            uncertain=self.html("Otec není jistý, v úvahu připadá i {os-0018}.") if n == OTHER_FATHER[1] else None,
            facts=self.facts(n) if dead else (),
            notes=tuple(self.blocks(x.text) for x in notes) if dead else (),
            father=self.link(who.father) if who.father is not None else None,
            mother=self.link(who.mother) if who.mother is not None else None,
            parents_family=self.parents_family(n),
            couples=self.couples(n),
            siblings=self.links(siblings(n)),
            ancestors=self.slots(n),
            articles=tuple(a.id for a in self.all(Article) if a.public and about in mark_targets(a.text)),
            media=tuple(MediaId(id) for id in PERSON_MEDIA.get(n, ())) if self.full else (),
            mentions=self.mentions(n) if self.full and dead else (),
            company=self.company(n) if self.full and dead else (),
            times=self.times(n) if dead else (),
            research=self.person_research(about) if self.full and dead else None,
        )

    def times(self, n: int) -> tuple[TimesRow, ...]:
        born, died = (parse_cs(x).start if x else None for x in (PEOPLE[n].born, PEOPLE[n].died))
        if born is None or died is None:
            return ()
        return lived_through(calendar(), born.year, died.year, Homes(()))

    def source(self, n: int, certainty: Certainty) -> SourceLabel:
        """The record of birth stands for every fact of the person."""
        record = self.records[RecordId(f"ci-{n:06d}")]
        register = record.source.number == 1
        if certainty is Certainty.FAMILY or not register:
            return SourceLabel(
                certainty=certainty, label="od rodiny", detail=None, record=record.id if self.full else None, url=None
            )
        if not self.full:
            return SourceLabel(certainty=certainty, label="matrika", detail=None, record=None, url=None)
        detail = f"Matrika narozených Testov, fol. {record.locator.folio}"
        return SourceLabel(certainty=certainty, label="matrika", detail=detail, record=record.id, url=record.url)

    def facts(self, n: int) -> tuple[FactRow, ...]:
        who = PEOPLE[n]
        proof = (self.source(n, who.certainty),)

        def row(kind: FactKind, when: str = "", place: str = "", text: Html = "") -> FactRow:
            others = self.other_births() if (n, kind) == (8, FactKind.BIRTH) else ()
            label, sources = czech(kind).capitalize(), () if text == UNKNOWN_YET else proof
            village = next((v for v in PLACES.values() if v.name == place), None)
            spot = (
                Spot(name=place, lat=village.lat, lon=village.lon, exact=False, guess=False)
                if village is not None
                else None
            )
            return FactRow(
                kind=kind, label=label, date=when, place=place, text=text, sources=sources, others=others, spot=spot
            )

        out = [row(FactKind.BIRTH, who.born, PLACES[who.place].name)]
        if who.job:
            out.append(row(FactKind.OCCUPATION, text=who.job))
        out.append(row(FactKind.DEATH, who.died, "Testov") if who.died else row(FactKind.DEATH, text=UNKNOWN_YET))
        return tuple(out)

    def other_births(self) -> tuple[OtherValue, ...]:
        story = RecordId("ci-000104") if self.full else None
        label = SourceLabel(certainty=Certainty.FAMILY, label="od rodiny", detail=None, record=story, url=None)
        return (OtherValue(date="1884", place="Lhotka", text="", sources=(label,)),)

    def couples(self, n: int) -> tuple[CoupleView, ...]:
        out: list[CoupleView] = []
        for id, pair in COUPLES.items():
            if n not in (pair.first, pair.second):
                continue
            other = pair.second if n == pair.first else pair.first
            partner = PersonLink(id=None, name=pair.partner_name) if other is None else self.link(other)
            out.append(
                CoupleView(
                    family=couple_id(id) if self.has_family(pair) else None,
                    partner=partner,
                    marriage=self.marriage(pair),
                    children=self.links(couple_children(pair)),
                )
            )
        known = {
            child for pair in COUPLES.values() if n in (pair.first, pair.second) for child in couple_children(pair)
        }
        alone = [k for k, who in PEOPLE.items() if n in (who.father, who.mother) and k not in known]
        if alone:  # the other parent is not known
            out.append(CoupleView(family=None, partner=None, marriage="", children=self.links(alone)))
        return tuple(out)

    def has_family(self, pair: Pair) -> bool:
        """A family of only living partners has no page in the overview."""
        return self.full or any(n is not None and not PEOPLE[n].private for n in (pair.first, pair.second))

    def marriage(self, pair: Pair) -> str:
        living = any(n is not None and PEOPLE[n].private for n in (pair.first, pair.second))
        return "" if living else pair.married + (", Testov" if pair.first == 8 else "")

    def parents_family(self, n: int) -> RelationshipId | None:
        for id, pair in COUPLES.items():
            if n in couple_children(pair):
                return couple_id(id) if self.has_family(pair) else None
        return None

    def family(self, id: int, pair: Pair) -> FamilyPage:
        partners = [self.link(n) for n in (pair.first, pair.second) if n is not None]
        if pair.partner_name:
            partners.append(PersonLink(id=None, name=pair.partner_name))
        return FamilyPage(
            id=couple_id(id),
            partners=tuple(partners),
            marriage=self.marriage(pair),
            children=self.links(couple_children(pair)),
            records=(RecordId("ci-000101"),) if self.full and id == 105 else (),
        )

    def line(self, n: int) -> LinePage:
        family = SURNAMES[n]
        assert family.head is not None
        id = surname_of(family.masculine)
        return LinePage(
            id=id,
            label="Novák z Testova" if n == 1 else family.masculine,
            color=COLORS[numbers(family.head)[0] - 8],
            founder=self.link(family.head),
            text=self.paragraph("Mlynářský rod od potoka." if n == 1 else None),
            spellings=(family.masculine, family.feminine),
            members=tuple(slot for slot in self.slots(ROOT) if slot.line == id),
        )

    # ------------------------------------------------------------ tree, map, home

    def tree(self) -> Tree:
        ids = self.tree_ids()
        persons: dict[str, TreePerson] = {}
        for n, id in ids.items():
            who = PEOPLE[n]
            hidden = id.startswith("z")
            persons[id] = TreePerson(
                id=id,
                name=ANONYMOUS if hidden else who.name,
                sex=Sex.U if hidden else who.sex,
                years="" if who.private else who.years,
                birth_place="" if who.private else PLACES[who.place].name,
                death_place="Testov" if who.died else "",
                living=who.private,
                relation=who.relation,
                certainty=who.certainty,
            )
        parents: dict[tuple[str, str], TreeParent] = {}
        links = [(p, n, True) for n, who in PEOPLE.items() for p in (who.father, who.mother) if p is not None]
        for parent, child, preferred in (*links, (*OTHER_FATHER, False)):
            if self.tie(parent, child):
                a, b = ids[parent], ids[child]
                sure = Certainty.DISPUTED if child == OTHER_FATHER[1] else Certainty.DOCUMENTED
                parents[a, b] = TreeParent(parent=a, child=b, certainty=sure, preferred=preferred)
        couples = [
            (c.first, c.second) for c in COUPLES.values() if c.second is not None and self.tie(c.first, c.second)
        ]
        return Tree(
            root=ids[ROOT],
            persons=tuple(persons.values()),
            parents=tuple(parents.values()),
            couples=tuple(TreeCouple(partners=(ids[a], ids[b])) for a, b in couples if self.tie(a, b)),
        )

    def tie(self, a: int, b: int) -> bool:
        """In the overview the living are tied only to the dead, or on the line of the root."""
        line = (TreeRelation.ROOT, TreeRelation.ANCESTOR)
        return (
            self.full
            or not (PEOPLE[a].private and PEOPLE[b].private)
            or (PEOPLE[a].relation in line and PEOPLE[b].relation in line)
        )

    def tree_ids(self) -> dict[int, str]:
        """The siblings of the root (20, 21) are one box in the overview; the daughter (24) has only living
        parents, so nothing would hold her there."""
        if self.full:
            return {n: str(pid(n)) for n in PEOPLE}
        hidden = {1: "z1", 2: "z2", 7: "z3", 20: "z4", 21: "z4", 23: "z5"}
        return {n: hidden.get(n) or str(pid(n)) for n in PEOPLE if n != 24}

    def place(self, n: int) -> MapPlace:
        village = PLACES[n]
        dead = {k: who for k, who in PEOPLE.items() if numbers(k) and not who.private}
        lived = [k for k, who in dead.items() if n == who.place or (n == 1 and who.died)]
        lines = sorted({line_of(k) for k in lived if line_of(k) is not None}, key=str)
        near = [k for k in lived if line_of(k) is None]
        groups = [MapGroup(line=None, persons=self.links(near))] if near else []
        groups += [MapGroup(line=x, persons=self.links(k for k in lived if line_of(k) == x)) for x in lines]
        born = [who.born[-4:] for who in dead.values() if who.place == n]
        died = [who.died[-4:] for who in dead.values() if n == 1 and who.died]
        years = sorted((*born, *died))
        return MapPlace(
            name=village.name, lat=village.lat, lon=village.lon, years=f"{years[0]}–{years[-1]}", groups=tuple(groups)
        )

    def events(self) -> tuple[MapEvent, ...]:
        out: list[MapEvent] = []
        for n, who in PEOPLE.items():
            if who.private or not numbers(n):
                continue
            for kind, when, place in ((FactKind.BIRTH, who.born, who.place), (FactKind.DEATH, who.died, 1)):
                if when:
                    year = int(when[-4:])
                    date = when.split(". ")
                    sure = who.certainty if kind is FactKind.BIRTH else Certainty.PROBABLE  # as the entities say
                    out.append(
                        MapEvent(
                            person=self.link(n), line=line_of(n), partner=None, kind=kind, year=year,
                            month=int(date[1]) if len(date) == 3 else None, order=year,
                            place=PLACES[place].name, at=list(PLACES).index(place), certainty=sure,
                        )
                    )  # fmt: skip
        out.append(
            MapEvent(
                person=self.link(8), line=line_of(8), partner=MapPartner(person=self.link(9), line=line_of(9)),
                kind=CoupleEventKind.MARRIAGE, year=1919, month=2, order=1919,
                place=PLACES[1].name, at=0, certainty=Certainty.DOCUMENTED,
            )
        )  # fmt: skip
        unknown: dict[str, int] = {FactKind.BIRTH: 0, FactKind.DEATH: 13}
        return tuple(sorted(out, key=lambda e: (e.year or 0, e.month or unknown.get(e.kind, 6), e.person.id or "")))

    def article(self, a: Article) -> ArticlePage:
        named = dict.fromkeys(id.number for id in mark_targets(a.text))
        return ArticlePage(
            id=a.id,
            title=a.title,
            html=self.blocks(a.text),
            teaser=self.paragraph(a.teaser) or None,
            on_home=a.on_home,
            persons=self.links(named),
            sources=self.cited() if a.sources else (),
            places=tuple(
                StoryPlace(name=PLACES[p.number].name, lat=PLACES[p.number].lat, lon=PLACES[p.number].lon)
                for p in a.places
            ),
            copies=False,
        )

    def cited(self) -> tuple[CitedSource, ...]:
        """Of the story of the mill; the overview says only where and when the register is from."""
        if self.edition is Edition.PREHLED:
            return (CitedSource(label="matrika: Testov 1885", detail=None, record=None, url=None),)
        book, kept = "https://archiv.example.org/kniha/1", "Archiv Smyšlenec, sign. 1"
        title = "Matrika narozených Testov"
        return (
            CitedSource(
                label="Narození – František Novák, 4. 10. 1885",
                detail=f"{title}, {kept}, fol. 18",
                record=RecordId("ci-000008"),
                url=book,
            ),
            CitedSource(label=title, detail=f"1850–1914, {kept}", record=None, url=book),
        )

    def news(self) -> tuple[NewsItem, ...]:
        def item(day: int, kind: NewsKind, text: str, n: int | None = None, partner: int | None = None) -> NewsItem:
            person = self.link(n) if n is not None else None
            names = " a ".join(self.link(x).name for x in (n, partner) if x is not None)
            text = f"{text}: {names}" if names else text
            article = ArticleId("za-0002") if kind is NewsKind.ARTICLE else None
            return NewsItem(date=date(2026, 12, day), kind=kind, text=text, person=person, article=article)

        full = (
            item(21, NewsKind.PERSON, "Přibyla nová osoba", 24),
            item(21, NewsKind.PICTURE, "Nová fotka nebo dokument", 15),
            NewsItem(date=date(2026, 12, 21), kind=NewsKind.HOUSE, text="Dům na mapě: Lhotka č. 7", person=self.link(8),
                     article=None),
        )  # fmt: skip
        return (
            *(full if self.full else ()),
            item(21, NewsKind.PARENTS, "Nově nalezení rodiče", 8),
            item(20, NewsKind.ARTICLE, "Nový příběh: Vozka ve válce"),
            item(18, NewsKind.PERSON, "Přibyla nová osoba", 19),
            item(12, NewsKind.BIRTH, "Doložené narození", 15),
            item(5, NewsKind.MARRIAGE, "Doložená svatba", 8, 9),
            item(1, NewsKind.DEATH, "Doložené úmrtí", 12),
        )

    def stats(self) -> Stats:
        ancestors = {n for n in pedigree(ROOT).values() if n != ROOT and n in self.shown}
        return Stats(
            ancestors=len(ancestors),
            documented=sum(PEOPLE[n].certainty is Certainty.DOCUMENTED for n in ancestors),
            generations=max(pedigree(ROOT)).bit_length(),
            records=sum(r.kind in (RecordKind.BIRTH, RecordKind.MARRIAGE) for r in self.with_page()),
        )
