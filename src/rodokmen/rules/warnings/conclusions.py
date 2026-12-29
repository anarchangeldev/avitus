"""Warnings about conclusions: persons, facts, identifications and relationships, and what they stand on."""

import re
from collections.abc import Hashable, Iterator, Set
from datetime import MAXYEAR, MINYEAR, date, timedelta
from itertools import combinations

from rodokmen.errors import RodokmenError
from rodokmen.labels import label
from rodokmen.matching import PROPOSE_MIN, ScoringCache, score_candidates
from rodokmen.model.common import Misreading
from rodokmen.model.conclusions import Couple, EventFact, Identification, NameFact, ParentChild, Person
from rodokmen.model.dates import DateBounds, GenDate
from rodokmen.model.dates_cs import format_cs
from rodokmen.model.enums import (
    Certainty,
    CoupleEventKind,
    FactKind,
    IdentificationState,
    InformationQuality,
    MisreadingField,
    ParentKind,
    PersonaRole,
    ReasoningState,
    RecordKind,
    Sex,
)
from rodokmen.model.family import Article, Note
from rodokmen.model.ids import EntityId, FactId, PersonaId, PersonId, RecordId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.refs import EvidenceRef
from rodokmen.model.research import Reasoning
from rodokmen.model.sources import Persona, Record
from rodokmen.model.text import mark_targets
from rodokmen.model.values import DateDetail, PlaceDetail, PlaceRef
from rodokmen.project import Project
from rodokmen.queries.facts import AnyFact, Conflict, conflicts, surest_fact, value_key
from rodokmen.queries.life_dates import (
    CHILDHOOD_DAYS,
    LAST_CHILD_DAYS,
    LONGEST_LIFE_DAYS,
    PREGNANCY_DAYS,
    before,
    days_of,
    event_days,
    months_apart,
)
from rodokmen.queries.resolve import resolve_id
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, column, each, find, find_fact
from rodokmen.storage.rows import MARK
from rodokmen.storage.store import Store

type _Conclusion = AnyFact | Identification | ParentChild | Couple

_NOT_IN_NAMES = (MisreadingField.PLACE, MisreadingField.DATE)

_CONCLUSION_KINDS = "('fact', 'identification', 'parent_child', 'couple')"

# The record that dates an event, and the role of the person it happened to. Other records only mention the event
# (the age in a death record, the father at a baptism), so their date says nothing about it.
_DATED_BY = {
    FactKind.BIRTH: (RecordKind.BIRTH, PersonaRole.CHILD),
    FactKind.BAPTISM: (RecordKind.BIRTH, PersonaRole.CHILD),
    FactKind.DEATH: (RecordKind.DEATH, PersonaRole.DECEASED),
    FactKind.BURIAL: (RecordKind.DEATH, PersonaRole.DECEASED),
}
# A record often has the day of the birth or death as its date, and these come after it.
_MAY_FOLLOW = (FactKind.BAPTISM, FactKind.BURIAL)


# --- identifications ------------------------------------------------------------------------------------------


def _k3(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A persona nobody has identified, although it fits a person well."""
    personas = column(
        store,
        """select id from persona p where not exists
             (select 1 from identification i where i.persona = p.id and i.state in (?, ?))""",
        IdentificationState.ACCEPTED.value,
        IdentificationState.PROPOSED.value,
    )
    cache = ScoringCache()
    for id in personas:
        persons = _likely_persons(store, PersonaId(id), cache)
        if persons:
            yield ResearchWarning(
                rule="K3",
                ids=(id, *persons),
                message=f"{id} není ztotožněná, sedí na {', '.join(persons)}",
                hint=f"rodokmen persona candidates {id} --propose",
            )


def _likely_persons(store: Store, persona: PersonaId, cache: ScoringCache) -> list[PersonId]:
    try:
        candidates = score_candidates(store, persona, cache)
    except RodokmenError:  # a broken file among those it reads: reported by the integrity rules
        return []
    return [c.person for c in candidates if c.score >= PROPOSE_MIN]


# --- facts and names --------------------------------------------------------------------------------------------


def _k4(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """An event that is not in the year up to the record that dates it (a baptism or burial: nor in the next one)."""
    marks = ", ".join("?" * len(_DATED_BY))
    facts = column(store, f"select id from fact where negated = 0 and kind in ({marks})", *(k.value for k in _DATED_BY))
    for id in facts:
        fact = find_fact(store, id)
        if not isinstance(fact, EventFact) or fact.certainty is Certainty.DISPROVED:
            continue
        event = fact.value.date
        said = _bounds(event)
        for evidence in fact.evidence:
            if event is None or said is None or not isinstance(evidence, EvidenceRef):
                continue
            record = _dated(store, fact.kind, evidence)
            written = _bounds(record)
            if record is not None and written is not None and not _agree(fact.kind, said, written):
                yield ResearchWarning(
                    rule="K4",
                    ids=(id, evidence.record),
                    message=f"{id} ({fact.person}, {label(fact.kind)} {format_cs(event)}) nesedí s datem zápisu"
                    f" {evidence.record}: {format_cs(record)}",
                    hint=f"rodokmen show {evidence.record}",
                )


def _dated(store: Store, event: FactKind, evidence: EvidenceRef) -> GenDate | None:
    """The date of the record, if it is the one that dates the event of this person."""
    kind, role = _DATED_BY[event]
    record = find(store, Record, evidence.record)
    if record is None or record.kind is not kind:
        return None
    if evidence.persona is not None:
        persona = find(store, Persona, evidence.persona)
        if persona is None or persona.role is not role:
            return None
    return record.date


def _agree(event: FactKind, said: DateBounds, written: DateBounds) -> bool:
    """Whether the date of the event overlaps the time its record allows; None in the bounds = open."""
    after = 1 if event in _MAY_FOLLOW else 0
    if said.latest is not None and written.earliest is not None and said.latest < _shift(written.earliest, -1):
        return False
    return said.earliest is None or written.latest is None or said.earliest <= _shift(written.latest, after)


def _shift(day: date, years: int) -> date:
    year = min(max(day.year + years, MINYEAR), MAXYEAR)
    leap_day = years != 0 and (day.month, day.day) == (2, 29)
    return date(year, day.month, 28 if leap_day else day.day)


def _bounds(when: GenDate | None) -> DateBounds | None:
    return when.bounds() if when is not None else None


def _k7(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """Different values of what a person has once, and nobody has chosen."""
    persons = column(
        store,
        "select person from fact where single = 1 and negated = 0 group by person, kind, name_kind having count(*) > 1",
    )
    for person in persons:
        for conflict in _conflicts(store, PersonId(person)):
            if conflict.preferred is None:
                yield ResearchWarning(
                    rule="K7",
                    ids=(person, *conflict.facts),
                    message=f"{person} má různé údaje ({label(conflict.kind)}) bez preferovaného: "
                    + ", ".join(conflict.facts),
                    hint="rodokmen prefer <tv>",
                )


def _conflicts(store: Store, person: PersonId) -> tuple[Conflict, ...]:
    try:
        return conflicts(store, person)
    except RodokmenError:  # a broken file among the facts: reported by the integrity rules
        return ()


def _k14(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A documented fact that nobody with first-hand knowledge stated. A negated one follows the same rule: that
    something did not happen is no better known from second hand."""
    for id in column(store, "select fact from fact_evidence where persona is not null"):
        fact = find_fact(store, id)
        if fact is None or fact.certainty is not Certainty.DOCUMENTED:
            continue
        if all(isinstance(e, EvidenceRef) and _is_secondary(store, e) for e in fact.evidence):
            yield ResearchWarning(
                rule="K14",
                ids=(id,),
                message=f"{id} ({fact.person}, {label(fact.kind)}) je „doloženo“ jen z druhé ruky",
                hint=f"sniž jistotu, nebo doplň přímý doklad: rodokmen edit {id}",
            )


def _is_secondary(store: Store, evidence: EvidenceRef) -> bool:
    persona = find(store, Persona, evidence.persona) if evidence.persona is not None else None
    return persona is not None and persona.information is InformationQuality.SECONDARY


def _k15(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A manual display name that covers for a missing preferred name."""
    ids = column(store, "select id from fact where kind = ? and negated = 0", FactKind.NAME.value)
    names = [n for id in ids if (n := find_fact(store, id)) is not None and n.certainty is not Certainty.DISPROVED]
    named = {n.person for n in names if n.preferred}
    to_choose = {n.person for n in names}
    for person in each(store, EntityKind.PERSON, Person):
        if person.display_name and person.id not in named:
            yield ResearchWarning(
                rule="K15",
                ids=(person.id,),
                message=f"{person.id} má ručně zadané zobrazované jméno, ale žádné preferované jméno",
                hint="rodokmen prefer <tv>" if person.id in to_choose else "doplň jméno jako tvrzení: rodokmen write",
            )


def _k17(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """The same fact more than once; its evidence belongs to one fact."""
    candidates = column(
        store,
        """select a.id from fact a join fact b on b.person = a.person and b.kind = a.kind and b.id != a.id
           where a.negated = 0 and b.negated = 0""",
    )
    same: dict[Hashable, list[AnyFact]] = {}
    for id in candidates:
        fact = find_fact(store, id)
        if fact is not None and fact.certainty is not Certainty.DISPROVED:
            same.setdefault((fact.person, fact.kind, value_key(fact)), []).append(fact)
    for facts in same.values():
        for group in _by_house(facts):
            if len(group) < 2:
                continue
            ids = tuple(f.id for f in group)
            keep = surest_fact(group).id
            yield ResearchWarning(
                rule="K17",
                ids=ids,
                message=f"{group[0].person} má tentýž údaj ({label(group[0].kind)}) víckrát: {', '.join(ids)}",
                hint=f"rodokmen fact merge {keep} {next(i for i in ids if i != keep)}",
            )


def _by_house(facts: list[AnyFact]) -> list[list[AnyFact]]:
    """Facts that agree (`value_key` leaves the house number out) apart by house, if they name different ones."""
    houses: dict[str | None, list[AnyFact]] = {}
    for fact in facts:
        place = None if isinstance(fact, NameFact) else fact.value.place
        houses.setdefault(place.house_number if place is not None else None, []).append(fact)
    return list(houses.values()) if len(houses.keys() - {None}) > 1 else [facts]


# --- what a conclusion stands on --------------------------------------------------------------------------------


def _k6(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A name, place or date still written the way that was proved to be a misreading."""
    for misreading in each(store, EntityKind.MISREADING, Misreading):
        for id in _still_read(store, misreading):
            yield ResearchWarning(
                rule="K6",
                ids=(id, misreading.id),
                message=f"{id}: zamítnuté čtení „{misreading.reading}“, správně „{misreading.correct}“"
                f" ({misreading.id})",
                hint=f"rodokmen edit {id}",
            )


def _still_read(store: Store, misreading: Misreading) -> Iterator[RecordId | PersonaId]:
    """The records and personas in the scope that still have the reading."""
    if misreading.field not in _NOT_IN_NAMES:
        yield from (p.id for p in _carriers(store, misreading))
        return
    dates = misreading.field is MisreadingField.DATE
    for record in _records_in_scope(store, misreading):
        texts = _date_texts(record.date) if dates else _place_texts(record.place)
        if any(_misread(misreading, text) for text in texts):
            yield record.id
    for persona in _in_scope(store, misreading):
        texts = [
            text
            for d in persona.details
            for text in (
                _date_texts(d.value if isinstance(d, DateDetail) else None)
                if dates
                else _place_texts(d.value if isinstance(d, PlaceDetail) else None)
            )
        ]
        if any(_misread(misreading, text) for text in texts):
            yield persona.id


def _misread_text(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A rejected reading of a name or a place that is still in a name of a person, in the text of a record or in what
    the family reads. K6 watches the personas; once they are corrected, nothing else would find these."""
    for misreading in each(store, EntityKind.MISREADING, Misreading):
        if misreading.field is MisreadingField.DATE:  # texts write dates in too many ways
            continue
        for id, texts in _told(store, misreading):
            if any(_misread(misreading, text) for text in texts if text):
                yield ResearchWarning(
                    rule="misread_text",
                    ids=(id, misreading.id),
                    message=f"{id}: v textu zůstalo zamítnuté čtení „{misreading.reading}“, "
                    f"správně „{misreading.correct}“ ({misreading.id})",
                    hint=f"rodokmen edit {id}; píše-li text o omylu schválně, nech ho",
                )


def _told(store: Store, misreading: Misreading) -> Iterator[tuple[str, tuple[str | None, ...]]]:
    """The texts the misreading may be in. With a scope only those that stand on its records or speak of its people:
    elsewhere the same word can be right."""
    records = {id for id in misreading.scope if isinstance(id, RecordId)}
    personas = {p.id: p.record for p in _in_scope(store, misreading)} if misreading.scope else {}
    records |= set(personas.values())
    people = {
        i.person
        for i in each(store, EntityKind.IDENTIFICATION, Identification)
        if i.persona in personas and i.state is IdentificationState.ACCEPTED
    }
    everywhere = not misreading.scope
    subjects: set[str] = {*records, *personas, *people}

    for record in each(store, EntityKind.RECORD, Record):
        if everywhere or record.id in records:
            transcript = record.transcript
            read = (transcript.original, transcript.czech) if transcript is not None else ()
            yield record.id, (record.title, record.summary, record.note, *read)
    for fact in each(store, EntityKind.FACT, NameFact):
        if fact.certainty is not Certainty.DISPROVED and (
            everywhere or any(isinstance(e, EvidenceRef) and e.record in records for e in fact.evidence)
        ):
            yield fact.id, (fact.value.name.given, fact.value.name.surname)
    for note in each(store, EntityKind.NOTE, Note):
        if everywhere or subjects & {*note.about, *mark_targets(note.text)}:
            yield note.id, (note.text,)
    for article in each(store, EntityKind.ARTICLE, Article):
        marked = mark_targets(f"{article.text}\n{article.teaser or ''}")
        if everywhere or subjects & {*article.sources, *marked}:
            yield article.id, (article.title, article.text, article.teaser)


def _date_texts(when: GenDate | None) -> list[str]:
    return [] if when is None else [when.original]


def _place_texts(place: PlaceRef | None) -> list[str]:
    return [] if place is None else [text for text in (place.original, place.house_number) if text]


def _records_in_scope(store: Store, misreading: Misreading) -> Iterator[Record]:
    """A persona in the scope says nothing about the date or place of its whole record."""
    if not misreading.scope:
        yield from each(store, EntityKind.RECORD, Record)
        return
    for id in misreading.scope:
        record = find(store, Record, id) if isinstance(id, RecordId) else None
        if record is not None:
            yield record


def _superseded_basis(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A conclusion drawn by a reasoning that no longer holds, or from a persona that was misread."""
    for reasoning in each(store, EntityKind.REASONING, Reasoning):
        if reasoning.state is ReasoningState.VALID:
            continue
        for id in column(
            store,
            f"""select src from ref join entity e on e.id = src
                where dst = ? and field in ('attribution.reasoning', 'reasoning') and e.kind in {_CONCLUSION_KINDS}""",
            reasoning.id,
        ):
            yield ResearchWarning(
                rule="superseded_basis",
                ids=(id, reasoning.id),
                message=f"{id} stojí na úvaze {reasoning.id}, která už neplatí ({label(reasoning.state)})",
                hint=f"rodokmen show {reasoning.id}",
            )
    for misreading in each(store, EntityKind.MISREADING, Misreading):
        for id in _standing_on(store, misreading):
            yield ResearchWarning(
                rule="superseded_basis",
                ids=(id, misreading.id),
                message=f"{id} stojí na chybném čtení {misreading.id} („{misreading.reading}“)",
                hint=f"rodokmen show {misreading.proof}",
            )


def _carriers(store: Store, misreading: Misreading) -> list[Persona]:
    """The personas in the scope that have the reading in a name."""
    if misreading.field in _NOT_IN_NAMES:
        return []
    return [p for p in _in_scope(store, misreading) if any(_misread(misreading, n.original) for n in p.names)]


def _in_scope(store: Store, misreading: Misreading) -> Iterator[Persona]:
    """The personas the misreading is about: named by the scope or in its records; all with an empty scope."""
    if not misreading.scope:
        yield from each(store, EntityKind.PERSONA, Persona)
        return
    ids: dict[str, None] = {}
    for id in misreading.scope:
        found = column(store, "select id from persona where record = ?", id) if isinstance(id, RecordId) else [id]
        ids.update(dict.fromkeys(found))
    for id in ids:
        persona = find(store, Persona, id)
        if persona is not None:
            yield persona


def _misread(misreading: Misreading, text: str) -> bool:
    """The reading stands in the text outside the correct form. It starts a word, so inflected forms count; a given
    name, a date and a number are whole words („Jan“ is not in „Janda“, „12“ not in „120“)."""
    reading = rf"(?<!\w){re.escape(misreading.reading)}"
    if re.search(reading, misreading.correct, re.IGNORECASE):  # else „Nowa“ would be found in the correct „Nowak“
        text = re.sub(rf"(?<!\w){re.escape(misreading.correct)}", "_", text, flags=re.IGNORECASE)
    if misreading.field in (MisreadingField.GIVEN, MisreadingField.DATE) or misreading.reading[-1:].isdigit():
        reading += r"(?!\w)"
    return re.search(reading, text, re.IGNORECASE) is not None


def _standing_on(store: Store, misreading: Misreading) -> list[str]:
    """The conclusions with evidence that still carries the reading, except those already rejected; quiet once the
    persona is corrected."""
    carriers = _carriers(store, misreading)
    personas = {p.id for p in carriers}
    records = {p.record for p in carriers}
    query = f"select src from ref join entity e on e.id = src where dst = ? and e.kind in {_CONCLUSION_KINDS}"
    candidates = {id for target in (*personas, *records) for id in column(store, query, target)}
    return [id for id in candidates if _stands_on(_conclusion(store, id), personas, records)]


def _stands_on(conclusion: _Conclusion | None, personas: Set[PersonaId], records: Set[RecordId]) -> bool:
    """Evidence without a persona stands on the whole record."""
    match conclusion:
        case None:
            return False
        case Identification():
            return conclusion.state is not IdentificationState.REJECTED and conclusion.persona in personas
        case Couple():
            evidence = (*conclusion.evidence, *(e for event in conclusion.events for e in event.evidence))
        case _:
            evidence = conclusion.evidence
    if conclusion.certainty is Certainty.DISPROVED:
        return False
    refs = [e for e in evidence if isinstance(e, EvidenceRef)]
    return any(e.record in records if e.persona is None else e.persona in personas for e in refs)


def _conclusion(store: Store, id: str) -> _Conclusion | None:
    return (
        find_fact(store, id)
        or find(store, Identification, id)
        or find(store, ParentChild, id)
        or find(store, Couple, id)
    )


# --- links and relationships ------------------------------------------------------------------------------------


def _redirected_mark(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A mark in a text that names an ID merged into another one, split or deleted."""
    rows = store.conn.execute(
        """select distinct r.src, r.dst from ref r join redirect d on d.old = r.dst
           where r.field = ? and not exists (select 1 from entity e where e.id = r.dst)""",
        (MARK,),
    )
    for src, old in rows.fetchall():
        new = _new_id(store, str(old))
        yield ResearchWarning(
            rule="redirected_mark",
            ids=(str(src), str(old)),
            message=f"{src}: značka míří na zrušené {old}" + (f", nově {new}" if new else ""),
            hint=f"rodokmen edit {src}",
        )


def _new_id(store: Store, old: str) -> EntityId | None:
    try:
        return resolve_id(store, old).id
    except RodokmenError:  # deleted or split: the author of the text has to choose
        return None


def _parent_sex_unknown(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A biological parent who is neither the father nor the mother, so the integrity rules skip the link."""
    rows = store.conn.execute(
        """select distinct pc.parent, pc.id from parent_child pc join person p on p.id = pc.parent
           where p.sex = ? and pc.kind = ? and pc.certainty != ?""",
        (Sex.U.value, ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value),
    )
    for parent, id in rows:
        yield ResearchWarning(
            rule="parent_sex_unknown",
            ids=(str(parent), str(id)),
            message=f"{parent} je biologický rodič ({id}), ale nemá určené pohlaví",
            hint=f"rodokmen edit {parent}",
        )


def _impossible_dates(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """A parent dead before the birth of the child, or a child themself then. Only what no reading of the dates
    allows; usually two people of one name taken for one, or a cross that belongs to somebody else."""
    rows = store.conn.execute(
        """select pc.parent, pc.child, p.sex from parent_child pc join person p on p.id = pc.parent
           where pc.kind = ? and pc.certainty != ?""",
        (ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value),
    )
    for parent, child, sex in rows.fetchall():
        child_birth = event_days(store, child, FactKind.BIRTH)
        if child_birth is None:
            continue
        born = child_birth[1]
        death, birth = event_days(store, parent, FactKind.DEATH), event_days(store, parent, FactKind.BIRTH)
        wait = timedelta(days=0 if sex == Sex.F.value else PREGNANCY_DAYS)
        if death is not None and before(death[1].latest, born.earliest, wait):
            what, fact = "zemřel(a) před jeho narozením", death[0]
        elif birth is not None and before(born.latest, birth[1].earliest, timedelta(days=-CHILDHOOD_DAYS)):
            what, fact = "měl(a) při jeho narození méně než 12 let", birth[0]
        else:
            continue
        yield ResearchWarning(
            rule="impossible_dates",
            ids=(parent, child, fact, child_birth[0]),
            message=f"{parent} je rodič {child}, ale {what} ({fact}, {child_birth[0]})",
            hint="ověř data v zápisech; nejsou to dva lidé téhož jména?",
        )


def _impossible_life(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """What cannot be in one life: a baptism or a death before the birth, an age over 110, a wedding of a child
    or of the dead. The same reserve as above."""
    weddings: dict[PersonId, list[tuple[str, DateBounds]]] = {}
    for couple in each(store, EntityKind.COUPLE, Couple):
        for event in couple.events:
            if event.kind is CoupleEventKind.MARRIAGE and (days := days_of(event.date)) is not None:
                for partner in couple.partners:
                    weddings.setdefault(partner, []).append((couple.id, days))
    for person in each(store, EntityKind.PERSON, Person):
        birth, death = event_days(store, person.id, FactKind.BIRTH), event_days(store, person.id, FactKind.DEATH)
        baptism = event_days(store, person.id, FactKind.BAPTISM)
        found: list[tuple[str, tuple[str, ...]]] = []
        if birth is not None:
            for other, what in ((baptism, "křest"), (death, "úmrtí")):
                if other is not None and before(other[1].latest, birth[1].earliest, timedelta(0)):
                    found.append((f"{what} je před narozením", (other[0], birth[0])))
            if death is not None and before(birth[1].latest, death[1].earliest, timedelta(days=LONGEST_LIFE_DAYS)):
                found.append(("dožil(a) by se víc než 110 let", (birth[0], death[0])))
        for couple, days in weddings.get(person.id, ()):
            if birth is not None and before(days.latest, birth[1].earliest, timedelta(days=-CHILDHOOD_DAYS)):
                found.append(("při svatbě by bylo méně než 12 let", (couple, birth[0])))
            if death is not None and before(death[1].latest, days.earliest, timedelta(0)):
                found.append(("svatba je až po úmrtí", (couple, death[0])))
        for what, ids in found:
            yield ResearchWarning(
                rule="impossible_life",
                ids=(person.id, *ids),
                message=f"{person.id}: {what} ({', '.join(ids)})",
                hint="ověř data v zápisech; nejsou to dva lidé téhož jména?",
            )


def _impossible_births(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """Children one mother cannot have had: after she was fifty, or a few months apart (twins may be a day or two)."""
    rows = store.conn.execute(
        """select pc.parent, pc.child from parent_child pc join person p on p.id = pc.parent
           where pc.kind = ? and pc.certainty != ? and p.sex = ? order by pc.parent, pc.child""",
        (ParentKind.BIOLOGICAL.value, Certainty.DISPROVED.value, Sex.F.value),
    )
    children: dict[str, list[tuple[str, FactId, DateBounds]]] = {}
    for mother, child in rows.fetchall():
        if (born := event_days(store, child, FactKind.BIRTH)) is not None:
            children.setdefault(mother, []).append((child, *born))
    for mother, born_to in children.items():
        birth = event_days(store, mother, FactKind.BIRTH)
        for child, fact, days in born_to:
            if birth is not None and before(birth[1].latest, days.earliest, timedelta(days=LAST_CHILD_DAYS)):
                yield ResearchWarning(
                    rule="impossible_births",
                    ids=(mother, child, birth[0], fact),
                    message=f"{mother} by při narození {child} bylo přes 51 let ({birth[0]}, {fact})",
                    hint="není matkou jiná žena téhož jména, třeba druhá manželka?",
                )
        for (one, fact, days), (other, other_fact, other_days) in combinations(born_to, 2):
            if months_apart(days, other_days):
                yield ResearchWarning(
                    rule="impossible_births",
                    ids=(mother, one, other, fact, other_fact),
                    message=f"{one} a {other} ({fact}, {other_fact}) mají matku {mother}, ale dělí je jen pár měsíců",
                    hint="ověř data a rodiče; nejsou to děti dvou matek téhož jména?",
                )


def _child_order(store: Store, _: Project) -> Iterator[ResearchWarning]:
    """Somebody among the ordered children of a couple who is not a child of both (of the one known) partners."""
    rows = store.conn.execute(
        "select parent, child from parent_child where certainty != ?", (Certainty.DISPROVED.value,)
    )
    links = {(str(parent), str(child)) for parent, child in rows}
    for couple in each(store, EntityKind.COUPLE, Couple):
        missing = {c: [p for p in couple.partners if (p, c) not in links] for c in couple.child_order}
        strangers = {child: parents for child, parents in missing.items() if parents}
        if strangers:
            who = ", ".join(f"{child} (chybí vztah k {' a '.join(parents)})" for child, parents in strangers.items())
            yield ResearchWarning(
                rule="child_order",
                ids=(couple.id, *strangers),
                message=f"{couple.id}: v pořadí dětí je {who}",
                hint="doplň vztah rodič–dítě, nebo oprav child_order",
            )


CONCLUSION_RULES: tuple[tuple[str, WarningRule], ...] = (
    ("K3", _k3),
    ("K4", _k4),
    ("K6", _k6),
    ("misread_text", _misread_text),
    ("K7", _k7),
    ("K14", _k14),
    ("K15", _k15),
    ("K17", _k17),
    ("superseded_basis", _superseded_basis),
    ("redirected_mark", _redirected_mark),
    ("parent_sex_unknown", _parent_sex_unknown),
    ("child_order", _child_order),
    ("impossible_dates", _impossible_dates),
    ("impossible_life", _impossible_life),
    ("impossible_births", _impossible_births),
)
