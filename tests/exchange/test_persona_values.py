"""Values of tree personas, on an invented family."""

from datetime import date

import pytest

from rodokmen.exchange.persona_names import UnregisteredName
from rodokmen.exchange.persona_values import (
    ChildLink,
    TreeCouple,
    TreePerson,
    person_values,
    relations,
)
from rodokmen.gedcom.tree import (
    GedEvent,
    GedFamily,
    GedFamilyLink,
    GedHeader,
    GedIndividual,
    GedMedia,
    GedName,
    GedTree,
)
from rodokmen.model.dates import GenDate, PartialDate
from rodokmen.model.enums import Calendar, DateModifier, DateQuality, DetailKind, NameKind, ParentKind, PersonaRole, Sex
from rodokmen.model.ids import Agent, PersonaId, RecordId, SurnameId
from rodokmen.model.sources import Persona
from rodokmen.model.values import (
    Age,
    AgeDetail,
    Attribution,
    DateDetail,
    PersonaDetail,
    PersonaName,
    PlaceDetail,
    PlaceRef,
    SexDetail,
    TextDetail,
)
from rodokmen.rules.privacy import LivingLimits

LIMITS = LivingLimits(born_from=1915, today=date(2026, 12, 20))
DEAD = GedEvent(tag="DEAT", date=GenDate(original="1950", start=PartialDate(year=1950)))


def day(year: int, month: int = 3, day: int = 4) -> GenDate:
    return GenDate(original=f"{day} {month} {year}", start=PartialDate(year=year, month=month, day=day))


def values(*events: GedEvent, notes: tuple[str, ...] = (), **kw: object) -> TreePerson:
    """The values of `@I1@`, who has a family with the dead `@I2@`."""
    ind = GedIndividual.model_validate({"xref": "@I1@", "events": events, "notes": notes} | kw)
    partner = GedIndividual(xref="@I2@", events=(DEAD,))
    t = tree([ind, partner], [GedFamily(xref="@F1@", husband="@I1@", wife="@I2@")])
    return person_values(ind, t, limits=LIMITS)


def dead(event: GedEvent) -> TreePerson:
    """The person of one event, with a death added when the event is not one."""
    return values(event) if event.tag in ("DEAT", "BURI") and not event.negated else values(event, DEAD)


def name(original: str, given: str | None = None, surname: str | None = None, **kw: object) -> GedName:
    data = {"original": original, "given": given, "surname": surname, "kind": NameKind.BIRTH}
    return GedName.model_validate(data | kw)


# ---------------------------------------------------------------- the whole value

M = NameKind.MARRIED


def test_model_accepts_the_values() -> None:
    p = values(
        DEAD,
        names=(name("Jan Kolář", "Jan", "Kollar", married="Malý, r.Dlouhý"),),
        notes=("viz {os-0001} a {cokoli}",),
    )
    persona = Persona(
        id=PersonaId("vy-000001"),
        record=RecordId("ci-000001"),
        role=PersonaRole.PRINCIPAL,
        names=tuple(
            PersonaName(**n.model_dump(), surname_id=SurnameId("pj-0001") if n.surname else None) for n in p.names
        ),
        details=p.details,
        note=p.note,
        attribution=Attribution(by=Agent("import:zd-0001")),
    )
    assert persona.note == "viz (os-0001) a (cokoli)"  # a foreign text never points to our entities


# ---------------------------------------------------------------- events

D = day(1850)
PLACE = PlaceRef(original="Testov")


def date_detail(kind: DetailKind) -> PersonaDetail:
    return DateDetail.model_validate({"kind": kind, "value": D})


def place_detail(kind: DetailKind) -> PersonaDetail:
    return PlaceDetail.model_validate({"kind": kind, "value": PLACE})


def text_detail(kind: DetailKind, value: str) -> PersonaDetail:
    return TextDetail.model_validate({"kind": kind, "value": value})


EVENT_PLACE = place_detail(DetailKind.EVENT_PLACE)

TABLE: list[tuple[str, str | None, tuple[PersonaDetail, ...], str | None]] = [
    ("BIRT", None, (date_detail(DetailKind.BIRTH_DATE), place_detail(DetailKind.BIRTH_PLACE)), None),
    ("CHR", None, (date_detail(DetailKind.BAPTISM_DATE), EVENT_PLACE), None),
    ("BAPM", None, (date_detail(DetailKind.BAPTISM_DATE), EVENT_PLACE), None),
    ("DEAT", "Y", (date_detail(DetailKind.DEATH_DATE), EVENT_PLACE), None),
    ("BURI", None, (date_detail(DetailKind.BURIAL_DATE), EVENT_PLACE), None),
    ("MARR", None, (date_detail(DetailKind.MARRIAGE_DATE), EVENT_PLACE), None),
    ("OCCU", "kovář", (text_detail(DetailKind.OCCUPATION, "kovář"),), "Povolání: kovář, 4. 3. 1850, Testov"),
    ("RELI", "katolík", (text_detail(DetailKind.RELIGION, "katolík"),), "Vyznání: katolík, 4. 3. 1850, Testov"),
    ("TITL", "Ing.", (text_detail(DetailKind.OTHER, "Titul: Ing."),), "Titul: Ing., 4. 3. 1850, Testov"),
    (
        "EDUC",
        "gymnázium",
        (text_detail(DetailKind.OTHER, "Vzdělání: gymnázium"),),
        "Vzdělání: gymnázium, 4. 3. 1850, Testov",
    ),
    ("RESI", None, (place_detail(DetailKind.RESIDENCE),), "Bydliště: 4. 3. 1850, Testov"),
    ("EMIG", None, (), "Vystěhování: 4. 3. 1850, Testov"),
    ("IMMI", None, (), "Přistěhování: 4. 3. 1850, Testov"),
    ("CONF", None, (), "Biřmování: 4. 3. 1850, Testov"),
    ("ADOP", None, (), "Adopce: 4. 3. 1850, Testov"),
    ("DIV", None, (), "Rozvod: 4. 3. 1850, Testov"),
    ("ENGA", None, (), "Zasnoubení: 4. 3. 1850, Testov"),
    ("MARB", None, (), "Ohlášky: 4. 3. 1850, Testov"),
    ("EVEN", "sraz", (), "Událost: sraz, 4. 3. 1850, Testov"),
    ("FACT", "vysoký", (), "Údaj: vysoký, 4. 3. 1850, Testov"),
    ("GRAD", None, (), "GRAD: 4. 3. 1850, Testov"),
]


@pytest.mark.parametrize(("tag", "value", "details", "note"), TABLE, ids=[row[0] for row in TABLE])
def test_every_tag_has_a_destination(
    tag: str, value: str | None, details: tuple[PersonaDetail, ...], note: str | None
) -> None:
    event = GedEvent(tag=tag, value=value, date=D, place="Testov")
    p = dead(event)
    rest = () if tag in ("DEAT", "BURI") else (DateDetail(kind=DetailKind.DEATH_DATE, value=day(1950)),)
    got = tuple(d for d in p.details if not (isinstance(d, DateDetail) and d.value == DEAD.date))
    assert got == details and len(p.details) == len(details) + len(rest)
    assert p.note == note


def test_attribute_that_fits_a_detail_leaves_no_note() -> None:
    assert dead(GedEvent(tag="OCCU", value="kovář")).note is None
    assert dead(GedEvent(tag="RESI", place="Testov", house_number="5")).note is None


def test_event_type_names_the_note_line() -> None:
    assert dead(GedEvent(tag="EVEN", type="Vojna", value="dragoun", date=D)).note == "Vojna: dragoun, 4. 3. 1850"
    assert dead(GedEvent(tag="MARR", type="církevní", date=D)).note == "Sňatek (církevní): 4. 3. 1850"


def test_death_age_and_cause() -> None:
    age = Age(original="70y", years=70)
    p = dead(GedEvent(tag="DEAT", age=age, cause="souchotiny", house_number="5"))
    assert p.details == (
        PlaceDetail(kind=DetailKind.DEATH_PLACE, value=PlaceRef(house_number="5")),
        AgeDetail(kind=DetailKind.AGE, value=age),
        TextDetail(kind=DetailKind.CAUSE_OF_DEATH, value="souchotiny"),
    )
    other = dead(GedEvent(tag="EMIG", age=age, cause="hlad", place="Testov", house_number="5"))
    assert other.note == "Vystěhování: Testov, č. 5, věk 70y, příčina: hlad"


@pytest.mark.parametrize(
    ("tag", "kind"),
    [
        ("CHR", DetailKind.BAPTISM_PLACE),
        ("BAPM", DetailKind.BAPTISM_PLACE),
        ("DEAT", DetailKind.DEATH_PLACE),
        ("BURI", DetailKind.BURIAL_PLACE),
    ],
)
def test_place_of_an_undated_event_says_whose_it_is(tag: str, kind: DetailKind) -> None:
    p = dead(GedEvent(tag=tag, place="Testov"))
    assert p.details[0] == place_detail(kind) and "Testov" not in (p.note or "")


def test_event_without_data() -> None:
    assert values(GedEvent(tag="DEAT", value="Y")).note == "Úmrtí: bez bližších údajů"
    assert values(GedEvent(tag="BIRT"), DEAD).note is None


def test_negated_event_is_only_a_note() -> None:
    p = values(DEAD, GedEvent(tag="MARR", negated=True, date=D))
    assert len(p.details) == 1 and p.note == "Sňatek: neproběhlo, 4. 3. 1850"


def test_notes_first_then_events() -> None:
    p = values(DEAD, GedEvent(tag="CONF", date=D, notes=("s bratrem",)), notes=("první", " "))
    assert p.note == "první\nBiřmování: 4. 3. 1850\nBiřmování – poznámka: s bratrem"


def test_sex() -> None:
    assert values(DEAD, sex=Sex.F).details[0] == SexDetail(kind=DetailKind.SEX, value=Sex.F)
    assert not any(isinstance(d, SexDetail) for d in values(DEAD).details)


# ---------------------------------------------------------------- living


def test_living_keeps_only_name_sex_and_birth_year() -> None:
    p = values(
        GedEvent(tag="BIRT", date=day(1950), place="Testov", notes=("doma",)),
        GedEvent(tag="CHR", date=day(1950, 4, 5)),
        GedEvent(tag="OCCU", value="kovář"),
        GedEvent(tag="EVEN", type="Vojna", date=day(1970)),
        names=(name("Anna Dvořáková", "Anna", "Dvořáková", married="Nováková"),),
        sex=Sex.F,
        uid="U1",
        notes=("tajné",),
        media=(GedMedia(file="a.jpg"),),
    )
    assert p == TreePerson(
        xref="@I1@",
        uid="U1",
        names=(
            UnregisteredName(original="Anna Dvořáková", given="Anna", surname="Dvořáková"),
            UnregisteredName(original="Anna Nováková", kind=M, given="Anna", surname="Nováková"),
        ),
        details=(
            SexDetail(kind=DetailKind.SEX, value=Sex.F),
            DateDetail(kind=DetailKind.BIRTH_DATE, value=GenDate(original="1950", start=PartialDate(year=1950))),
        ),
        living=True,
    )


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        (
            GenDate(
                original="BET 3 MAY 1950 AND 4 JUN 1951",
                modifier=DateModifier.BETWEEN,
                start=PartialDate(year=1950, month=5, day=3),
                end=PartialDate(year=1951, month=6, day=4),
                derivation_note="podle 3. 5.",
            ),
            GenDate(
                original="mezi 1950 a 1951",
                modifier=DateModifier.BETWEEN,
                start=PartialDate(year=1950),
                end=PartialDate(year=1951),
            ),
        ),
        (
            GenDate(
                original="BET 3 MAY 1950 AND 4 JUN 1950",
                modifier=DateModifier.BETWEEN,
                start=PartialDate(year=1950, month=5, day=3),
                end=PartialDate(year=1950, month=6, day=4),
            ),
            GenDate(original="1950", start=PartialDate(year=1950)),
        ),
        (
            GenDate(
                original="ABT MAY 1950",
                quality=DateQuality.ABOUT,
                start=PartialDate(year=1950, month=5),
                calendar=Calendar.JULIAN,
            ),
            GenDate(
                original="asi 1950 (jul.)",
                quality=DateQuality.ABOUT,
                start=PartialDate(year=1950),
                calendar=Calendar.JULIAN,
            ),
        ),
        (GenDate(original="3. května před válkou"), None),
    ],
)
def test_living_birth_date_never_leaks_the_day(date: GenDate, expected: GenDate | None) -> None:
    details = values(GedEvent(tag="BIRT", date=date)).details
    assert details == (() if expected is None else (DateDetail(kind=DetailKind.BIRTH_DATE, value=expected),))


def year(y: int, modifier: DateModifier = DateModifier.EXACT, end: int | None = None) -> GedEvent:
    last = PartialDate(year=end) if end else None
    return GedEvent(tag="BIRT", date=GenDate(original="x", modifier=modifier, start=PartialDate(year=y), end=last))


@pytest.mark.parametrize(
    ("events", "living"),
    [
        ((), True),
        ((year(1914),), False),
        ((year(1915),), True),
        ((year(1914), year(1920)), True),
        ((year(1914, DateModifier.BETWEEN, 1916),), True),
        ((year(1900, DateModifier.BEFORE),), False),
        ((year(1800, DateModifier.AFTER),), True),
        ((GedEvent(tag="BIRT", date=GenDate(original="kdysi")),), True),
        ((GedEvent(tag="BIRT", negated=True, date=day(1800)),), True),
        # a baptism stands in for a missing birth; an uninterpreted birth may mean any later time
        ((GedEvent(tag="CHR", date=day(1750)),), False),
        ((GedEvent(tag="BAPM", date=day(1750)),), False),
        ((GedEvent(tag="BIRT", date=GenDate(original="kdysi")), GedEvent(tag="CHR", date=day(1750))), True),
        ((GedEvent(tag="CHR", date=day(1915)),), True),
        ((GedEvent(tag="CHR", date=GenDate(original="kdysi")),), True),
        ((GedEvent(tag="CHR", negated=True, date=day(1750)),), True),
        ((year(1950), GedEvent(tag="CHR", date=day(1750))), True),
        ((year(1800, DateModifier.AFTER), GedEvent(tag="CHR", date=day(1850))), True),
        # a year before 1000 is a misread short one, it says nothing
        ((year(35),), True),
        ((year(35, DateModifier.BETWEEN, 1850),), True),
        ((year(1850), year(35)), True),
        ((GedEvent(tag="CHR", date=day(35)),), True),
        ((year(35), GedEvent(tag="DEAT", value="Y")), False),
        ((year(1950), GedEvent(tag="DEAT", value="Y")), False),
        ((year(1950), GedEvent(tag="DEAT", place="Testov")), False),
        ((year(1950), GedEvent(tag="DEAT", cause="stáří")), False),
        ((year(1950), GedEvent(tag="BURI", value="Y")), False),
        # nothing says that it happened
        ((year(1950), GedEvent(tag="DEAT")), True),
        ((year(1950), GedEvent(tag="BURI", notes=("nevíme",))), True),
        ((year(1950), GedEvent(tag="DEAT", value="Y", negated=True)), True),
        ((year(1950), GedEvent(tag="DEAT", date=day(1890))), True),  # one of the two is wrong
        ((year(1950), GedEvent(tag="DEAT", negated=True)), True),
        ((year(1950), GedEvent(tag="DEAT", date=GenDate(original="?"))), True),
        ((year(1950), GedEvent(tag="BURI", date=GenDate(original="kdysi"))), True),
        ((year(1950), GedEvent(tag="DEAT", value="Y", date=GenDate(original="?"))), False),
        ((year(1950), GedEvent(tag="BURI", place="Testov", date=GenDate(original="?"))), False),
    ],
)
def test_who_is_living(events: tuple[GedEvent, ...], living: bool) -> None:
    assert values(*events).living is living


@pytest.mark.parametrize(
    ("events", "died"),
    [
        ((GedEvent(tag="DEAT", value="Y"),), True),
        ((GedEvent(tag="DEAT", place="Testov"),), False),
        ((GedEvent(tag="BURI", place="Testov"),), False),
        ((year(1800), GedEvent(tag="DEAT")), False),
        ((year(1800), GedEvent(tag="DEAT", negated=True)), False),
        ((year(1800),), False),
        ((GedEvent(tag="DEAT", date=day(1850)),), False),  # the date says it, as the place does
        ((GedEvent(tag="DEAT", cause="stáří"),), False),
        ((GedEvent(tag="DEAT", value="Y", date=GenDate(original="?")),), True),  # the date alone would not say it
        ((GedEvent(tag="DEAT", place="Testov", date=GenDate(original="?")),), True),
    ],
)
def test_death_without_details_is_stored(events: tuple[GedEvent, ...], died: bool) -> None:
    assert values(*events).died is died


def test_misread_year_of_a_living_person_is_not_stored() -> None:
    assert values(year(35)).details == ()


def test_baptism_of_a_living_person_is_not_stored() -> None:
    p = values(GedEvent(tag="CHR", date=day(1950), place="Testov"))
    assert p.living and p.details == () and p.note is None


def test_restricted_person_is_treated_as_living_without_the_year() -> None:
    p = values(year(1800), DEAD, restricted=True, notes=("x",), media=(GedMedia(file="a.jpg"),))
    assert p.living and p.restricted and p.details == () and p.note is None and p.media == ()


def test_media_of_a_dead_person_kept() -> None:
    media = (GedMedia(file="b.jpg"), GedMedia(file="a.jpg"))
    assert values(DEAD, media=media).media == media


# ---------------------------------------------------------------- marriage events of an individual

COUPLE_EVENTS = [
    *(GedEvent(tag=tag, date=D, place="Testov", notes=("tajné",)) for tag in ("MARR", "DIV", "ENGA", "MARB")),
    *(
        GedEvent(tag="EVEN", type=type, date=D, place="Testov", notes=("tajné",))
        for type in (
            # the labels of ANUL, MARC, MARL, MARS, DIVF and SLGS from the readers
            "anulování sňatku",
            "anulování sňatku – církevní",
            "svatební smlouva",
            "povolení k sňatku",
            "majetkové vyrovnání před sňatkem",
            "žádost o rozvod",
            "pečetění k partnerovi (mormonský obřad)",
            "Církevní sňatek",  # a text of the file
            "Wedding",
            "Rozluka",
            "separace",
            "Majetkové vyrovnání",
            "prohlášení za neplatné",
            "ANUL",
        )
    ),
    GedEvent(tag="FACT", value="druhá svatba", notes=("tajné",)),
    GedEvent(tag="ANUL", date=D),
    GedEvent(tag="MARR", negated=True, date=D),
]


def married(event: GedEvent, partner: GedIndividual | None, *families: GedFamily, **kw: object) -> TreePerson:
    ind = one(1, DEAD, event, GedEvent(tag="CONF"), **kw)
    return person_values(ind, tree([ind, *([partner] if partner else [])], list(families)), limits=LIMITS)


WITHOUT_MARRIAGE = ((DateDetail(kind=DetailKind.DEATH_DATE, value=DEAD.date or D),), "Biřmování: bez bližších údajů")


@pytest.mark.parametrize("event", COUPLE_EVENTS, ids=lambda e: f"{e.tag}-{e.type or e.value}")
def test_marriage_events_need_a_dead_partner(event: GedEvent) -> None:
    family = GedFamily(xref="@F1@", husband="@I1@", wife="@I2@")
    kept = married(event, one(2, DEAD), family)
    assert (kept.details, kept.note) != WITHOUT_MARRIAGE
    for p in (
        married(event, one(2), family),  # living
        married(event, one(2, DEAD, restricted=True), family),
        married(event, None, family),  # the partner is not in the file
        married(event, None),  # no family at all
        married(event, one(2, DEAD), fams=("@F7@",)),  # the family is not in the file
        married(event, one(2, DEAD), family, GedFamily(xref="@F2@", husband="@I3@", wife="@I1@")),  # one of two
    ):
        assert (p.details, p.note) == WITHOUT_MARRIAGE


# ---------------------------------------------------------------- relations


def tree(people: list[GedIndividual], families: list[GedFamily]) -> GedTree:
    return GedTree(
        header=GedHeader(),
        individuals={p.xref: p for p in people},
        families={f.xref: f for f in families},
        dropped={},
    )


def one(n: int, *events: GedEvent, **kw: object) -> GedIndividual:
    return GedIndividual.model_validate({"xref": f"@I{n}@", "events": events} | kw)


def test_child_of_with_pedigree() -> None:
    t = tree(
        [
            one(1),
            one(2),
            one(
                3, DEAD, famc=(GedFamilyLink(family="@F2@", pedigree=ParentKind.ADOPTIVE), GedFamilyLink(family="@F9@"))
            ),
            one(4),
        ],
        [
            GedFamily(xref="@F1@", husband="@I1@", wife="@I2@", children=("@I4@", "@I3@", "@I8@", "@I1@")),
            GedFamily(xref="@F2@", husband="@I1@", wife="@I7@", children=("@I3@",)),
        ],
    )
    assert relations(t, limits=LIMITS).child_of == (
        ChildLink(child="@I1@", parent="@I2@"),
        ChildLink(child="@I3@", parent="@I1@", pedigree=ParentKind.ADOPTIVE),  # once, although in two families
        ChildLink(child="@I3@", parent="@I2@"),
        ChildLink(child="@I4@", parent="@I1@"),
        ChildLink(child="@I4@", parent="@I2@"),
    )


@pytest.mark.parametrize(
    ("stated", "stored"),
    [
        (None, None),
        (ParentKind.BIOLOGICAL, ParentKind.BIOLOGICAL),
        *((kind, ParentKind.UNKNOWN) for kind in ParentKind if kind is not ParentKind.BIOLOGICAL),
    ],
)
def test_pedigree_of_a_living_child_does_not_leak(stated: ParentKind | None, stored: ParentKind | None) -> None:
    child = one(2, famc=(GedFamilyLink(family="@F1@", pedigree=stated),))
    t = tree([one(1, DEAD), child], [GedFamily(xref="@F1@", husband="@I1@")])
    assert relations(t, limits=LIMITS).child_of == (ChildLink(child="@I2@", parent="@I1@", pedigree=stored),)


def test_couple_with_marriage() -> None:
    family = GedFamily(
        xref="@F1@",
        uid="U",
        husband="@I1@",
        wife="@I2@",
        events=(GedEvent(tag="MARR", place="Testov"), GedEvent(tag="DIV", date=D)),
        notes=("oddáni doma",),
    )
    t = tree([one(1, DEAD), one(2, DEAD)], [family])
    assert relations(t, limits=LIMITS).couples == (
        TreeCouple(
            xref="@F1@",
            uid="U",
            husband="@I1@",
            wife="@I2@",
            details=(EVENT_PLACE,),
            note="oddáni doma\nRozvod: 4. 3. 1850",
        ),
    )


@pytest.mark.parametrize("wife", [one(2), one(2, DEAD, restricted=True), None])
def test_marriage_with_a_living_partner_left_out(wife: GedIndividual | None) -> None:
    family = GedFamily(xref="@F1@", husband="@I1@", wife="@I2@", events=(GedEvent(tag="MARR", date=D),), notes=("x",))
    t = tree([one(1, DEAD), *([wife] if wife else [])], [family])
    expected = TreeCouple(xref="@F1@", husband="@I1@", wife="@I2@" if wife else None)  # unknown: may be living
    assert relations(t, limits=LIMITS).couples == (expected,)


@pytest.mark.parametrize("dead", [True, False])
def test_partner_known_only_from_fams_counts(dead: bool) -> None:
    """`@I2@` says it belongs to the family, but the family does not name it."""
    marriage = GedEvent(tag="MARR", date=D)
    partner = one(2, *((DEAD,) if dead else ()), fams=("@F1@",))
    family = GedFamily(xref="@F1@", husband="@I1@", events=(marriage,))
    details = (date_detail(DetailKind.MARRIAGE_DATE),) if dead else ()
    assert (married(marriage, partner, family).details == WITHOUT_MARRIAGE[0]) is not dead
    couples = relations(tree([one(1, DEAD), partner], [family]), limits=LIMITS).couples
    assert couples == (TreeCouple(xref="@F1@", husband="@I1@", details=details),)


def test_family_of_one_partner_or_none() -> None:
    marriage = (GedEvent(tag="MARR", date=D),)
    t = tree([one(1, DEAD)], [GedFamily(xref="@F1@", wife="@I1@", events=marriage), GedFamily(xref="@F2@")])
    assert relations(t, limits=LIMITS).couples == (
        TreeCouple(xref="@F1@", wife="@I1@", details=(date_detail(DetailKind.MARRIAGE_DATE),)),
    )
