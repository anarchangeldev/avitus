"""The work a session does most often, on the real converted data: how many calls it takes (návrh ch. 12).

Every call of `command` is one call of the tool; the comment of a scenario says how many it may take."""

import json

import pytest
from pydantic import JsonValue

from rodokmen.commands.check import IntegrityOutput
from rodokmen.commands.search import SearchStartOutput
from rodokmen.model.enums import FactKind
from rodokmen.model.ids import LeadId, PersonId
from rodokmen.model.kinds import EntityKind
from rodokmen.model.research import Lead, Search
from rodokmen.project import Project
from rodokmen.queries.person import PersonCard
from rodokmen.queries.status import StatusOutput
from rodokmen.research.current import current_search
from rodokmen.write.apply import FindingResult
from tests.project import open_store
from tests.real.conftest import Command

WRITE_BUDGET = 1_000  # characters, `write` and `search …`


def test_start_of_a_session(real_project: Project, command: Command) -> None:
    """Ú6, 1 call: the leads, where to go on and what waits."""
    output = StatusOutput.model_validate_json(command(real_project, "status"))
    assert output.counts["persons"] and output.leads.items and output.next.items


def test_what_is_known_about_a_person(real_project: Project, command: Command) -> None:
    """Ú3, 1 call: parents, facts with evidence and leads."""
    root = real_project.config.root_person
    assert root is not None
    card = PersonCard.model_validate_json(command(real_project, "person", "show", root))
    assert card.parents and card.facts.items
    assert all(f.evidence for f in (*card.names.items, *card.facts.items))
    assert len(card.leads.items) + card.leads.more == len(_leads(real_project).get(root, ()))


def test_open_leads_are_on_the_card(real_project: Project, command: Command) -> None:
    """The root person need not have a lead, so the person with the most of them shows it."""
    leads = _leads(real_project)
    if not leads:
        pytest.skip("žádná stopa není o osobě")
    person = max(sorted(leads), key=lambda p: len(leads[p]))
    card = PersonCard.model_validate_json(command(real_project, "person", "show", person, "--detail"))
    assert {lead.id for lead in card.leads.items} == leads[person]


def _leads(project: Project) -> dict[PersonId, set[LeadId]]:
    """The leads about each person, straight from the files: the card finds them through the index."""
    found: dict[PersonId, set[LeadId]] = {}
    files = list((project.root / "data" / EntityKind.LEAD).glob("*.json"))
    assert files
    for lead in (Lead.model_validate_json(f.read_bytes()) for f in files):
        for about in lead.about:
            if isinstance(about, PersonId):
                found.setdefault(about, set()).add(lead.id)
    return found


def test_finding_written(writable_project: Project, command: Command) -> None:
    """Ú2, 2 calls: `search start` and one `write` with the record, the conclusions and the end of the search."""
    project = writable_project
    person, source = _person_and_source(project)

    started = command(project, "search", "start", "Křest v Testově", "--person", person, "--source", source)
    written = command(project, "write", data=json.dumps(_christening(person, source)))

    assert len(started) <= WRITE_BUDGET and len(written) <= WRITE_BUDGET
    result = FindingResult.model_validate_json(written)
    assert result.note is None and len(result.created) == 7
    search = SearchStartOutput.model_validate_json(started).search
    assert result.search == search and current_search(project.root) is None
    with open_store(project) as store:
        ended = store.get_as(Search, search)
    assert ended.result is not None and len(ended.coverage) == 1
    assert IntegrityOutput.model_validate_json(command(project, "check", "--integrity")).ok
    card = PersonCard.model_validate_json(command(project, "person", "show", person))
    (baptism,) = (f for f in card.facts.items if f.kind is FactKind.BAPTISM)
    assert baptism.id == result.created["@krest"] and baptism.evidence == (result.created["@dite"],)


def _person_and_source(project: Project) -> tuple[str, str]:
    """A person without a baptism and with few facts (so the card shows them all), and the source of a birth."""
    with open_store(project) as store:
        person = store.conn.execute(
            """select p.id from person p join fact f on f.person = p.id
               group by p.id having sum(f.kind = 'baptism') = 0 order by count(*), p.id limit 1"""
        ).fetchone()
        source = store.conn.execute("select source from record where kind = 'birth' order by id limit 1").fetchone()
    return str(person[0]), str(source[0])


def _christening(person: str, source: str) -> JsonValue:
    evidence: JsonValue = [{"record": "@zapis", "persona": "@dite"}]
    date: JsonValue = {"original": "3. 5. 1811", "start": {"year": 1811, "month": 5, "day": 3}}

    def persona(key: str, role: str, given: str) -> JsonValue:
        name: JsonValue = {
            "original": f"{given} Zkušební",
            "given": given,
            "surname": "Zkušební",
            "surname_id": "@prijmeni",
        }
        return {"kind": "persona", "key": key, "data": {"record": "@zapis", "role": role, "names": [name]}}

    identification: JsonValue = {
        "persona": "@dite",
        "person": person,
        "state": "accepted",
        "certainty": "documented",
        "reason": f"Zkušební zápis o křtu {{{person}}}.",
    }
    fact: JsonValue = {
        "kind": "baptism",
        "person": person,
        "certainty": "documented",
        "evidence": evidence,
        "value": {"date": date, "place": {"original": "Testov"}},
    }
    cover: JsonValue = {"source": source, "frames": "15-19", "thoroughness": "with_evidence"}
    return {
        "drafts": [
            {"kind": "surname", "key": "@prijmeni", "data": {"name": "Zkušební", "stems": ["zkusebni"]}},
            {"kind": "record", "key": "@zapis", "data": {"source": source, "kind": "birth", "date": date}},
            persona("@dite", "child", "Josef"),
            persona("@otec", "father", "Jan"),
            persona("@matka", "mother", "Anna"),
            {"kind": "identification", "key": "@ztotozneni", "data": identification},
            {"kind": "fact", "key": "@krest", "data": fact},
        ],
        "search": {"cover": [cover], "end": {"result": "found", "finding": "Zkušební křest nalezen."}},
    }
