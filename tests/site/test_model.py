"""The type of the website refuses what its edition must not say, wherever it stands."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from rodokmen.site.model import ANONYMOUS, Edition, SiteData
from tests.site.sample import sample_site

type Json = Any  # the data as a plain tree, so that a test can break any place of it
type Change = Callable[[Json], object]

LIVING = {"id": "os-0001", "name": "Jan Novák", "years": "", "living": True}
HIDDEN = {"id": None, "name": ANONYMOUS, "years": "", "living": True}
OVERVIEW, FULL = Edition.PREHLED, Edition.VSE
_JSON = {edition: sample_site(edition).model_dump_json() for edition in Edition}


def by_id(items: list[Json], id: str) -> Json:
    return next(x for x in items if x["id"] == id)


def person(d: Json, id: str = "os-0008") -> Json:
    return by_id(d["persons"], id)


def family(d: Json, id: str = "vz-000109") -> Json:
    return by_id(d["families"], id)


def record(d: Json, id: str) -> Json:
    return by_id(d["research"]["records"], id)


def changed(edition: Edition, change: Change) -> SiteData:
    data = json.loads(_JSON[edition])
    change(data)
    return SiteData.model_validate_json(json.dumps(data))


def refuses(edition: Edition, change: Change, match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        changed(edition, change)


# every list and field where a link to a person may stand: puts `link` there
type Put = Callable[[Json, Json], object]
LINKS: dict[str, Put] = {
    "slot": lambda d, link: d["ancestors"][0].update(person=link),
    "slot_of_a_person": lambda d, link: person(d)["ancestors"][0].update(person=link),
    "father": lambda d, link: person(d).update(father=link),
    "mother": lambda d, link: person(d).update(mother=link),
    "partner": lambda d, link: person(d)["couples"][0].update(partner=link, marriage=""),
    "child": lambda d, link: person(d)["couples"][0]["children"].append(link),
    "sibling": lambda d, link: person(d)["siblings"].append(link),
    "family_partner": lambda d, link: family(d)["partners"].append(link),
    "family_child": lambda d, link: family(d)["children"].append(link),
    "founder": lambda d, link: d["lines"][0].update(founder=link),
    "line_member": lambda d, link: d["lines"][0]["members"][0].update(person=link),
    "article": lambda d, link: d["articles"][1]["persons"].append(link),
}
_ONLY_FULL: dict[str, Put] = {
    "question": lambda d, link: d["questions"][0]["persons"].append(link),
    "record": lambda d, link: record(d, "ci-000101").update(persons=[link], date="", summary="", original="", czech=""),
    "lead": lambda d, link: d["research"]["leads"][0]["persons"].append(link),
    "search": lambda d, link: d["research"]["searches"][0]["persons"].append(link),
    "reasoning": lambda d, link: d["research"]["reasonings"][0]["persons"].append(link),
    "news": lambda d, link: d["news"][0].update(person=link),
}
FULL_LINKS = LINKS | _ONLY_FULL


def _no_marriage_dates(d: Json) -> None:
    for m in (*d["research"]["mentions"], *(m for p in d["persons"] for m in p["mentions"])):
        if m["record"] == "ci-000101":
            m.update({"date": "", "about": "", "note": "", "reason": ""} if "about" in m else {"date": ""})


@pytest.mark.parametrize("place", LINKS)
def test_overview_refuses_a_living_person_with_a_name(place: str) -> None:
    put = LINKS[place]
    changed(OVERVIEW, lambda d: put(d, HIDDEN))  # the anonymous link may stand there
    for leak in ({"id": "os-0001"}, {"name": "Jan Novák"}, {"years": "* 1980"}, {"id": "os-0004"}):
        refuses(OVERVIEW, lambda d, leak=leak: put(d, HIDDEN | leak), "žijící")


@pytest.mark.parametrize("place", FULL_LINKS)
def test_full_link_to_a_living_person_has_no_years(place: str) -> None:
    def put(d: Json, link: Json) -> None:
        FULL_LINKS[place](d, link)
        _no_marriage_dates(d)

    changed(FULL, lambda d: put(d, LIVING))
    refuses(FULL, lambda d: put(d, LIVING | {"years": "* 1980"}), "žijící má roky")


@pytest.mark.parametrize("place", FULL_LINKS)
def test_link_cannot_pass_a_living_person_for_dead(place: str) -> None:
    refuses(FULL, lambda d: FULL_LINKS[place](d, LIVING | {"living": False, "years": "* 1980"}), "se neshodnou")


def test_anonymous_name_means_living() -> None:
    refuses(OVERVIEW, lambda d: person(d).update(father=HIDDEN | {"living": False}), "bez living")


@pytest.mark.parametrize("field", ["media", "questions", "research"])
def test_overview_refuses_media_questions_research(field: str) -> None:
    full = json.loads(_JSON[FULL])
    refuses(OVERVIEW, lambda d: d.update({field: full[field]}), f"{field}: patří jen do vydání vse")


_LABEL = {"certainty": "documented", "label": "matrika", "detail": None, "record": None, "url": None}
_MENTION = {
    "record": "ci-000008",
    "date": "",
    "title": "Křest",
    "role": "dítě",
    "as_written": "Franz",
    "certainty": "documented",
    "reason": "",
}


_INSIDE_A_PAGE: list[Change] = [
    lambda d: person(d)["facts"][0].update(sources=[_LABEL | {"record": "ci-000008"}]),
    lambda d: person(d)["facts"][0].update(sources=[_LABEL | {"url": "https://archiv.example.org/1"}]),
    lambda d: person(d)["facts"][0].update(sources=[_LABEL | {"detail": "fol. 7"}]),
    lambda d: person(d)["facts"][0]["others"][0].update(sources=[_LABEL | {"record": "ci-000104"}]),
    lambda d: d["articles"][0]["sources"][0].update(record="ci-000008"),
    lambda d: d["articles"][0]["sources"][0].update(detail="fol. 7"),
    lambda d: person(d).update(mentions=[_MENTION]),
    lambda d: person(d).update(media=["so-000001"]),
    lambda d: person(d).update(research={"leads": [], "searches": [], "reasonings": []}),
    lambda d: family(d).update(records=["ci-000101"]),
    lambda d: d["site"].update(intro_image="so-000001"),
    lambda d: d["articles"][0].update(html='<p><a href="/zapis/ci-000101/">zápis</a></p>'),
    lambda d: d["site"].update(footer='<p><a href="/media/abc.webp">snímek</a></p>'),
]


@pytest.mark.parametrize("change", _INSIDE_A_PAGE)
def test_overview_refuses_records_and_pictures_inside_a_page(change: Change) -> None:
    refuses(OVERVIEW, change, "vydání vse|jen slovo|jen název a adresu")


def test_overview_has_no_page_for_a_living_person() -> None:
    full = json.loads(_JSON[FULL])
    refuses(OVERVIEW, lambda d: d["persons"].append(person(full, "os-0001")), "nesmí mít kartu")


@pytest.mark.parametrize("edition", Edition)
def test_text_cannot_link_to_a_person_without_a_page(edition: Edition) -> None:
    missing = "os-0001" if edition is OVERVIEW else "os-0099"
    link = f'<p><a href="/osoba/{missing}/">on</a></p>'
    refuses(edition, lambda d: d["articles"][0].update(html=link), f"text jmenuje {missing}")


def test_full_refuses_details_of_a_living_person() -> None:
    dead = person(json.loads(_JSON[FULL]))
    details = {
        "years": "* 1980",
        "uncertain": "<p>Otec není jistý.</p>",
        "facts": dead["facts"],
        "notes": ["<p>Text</p>"],
        "mentions": dead["mentions"],
        "research": dead["research"],
    }
    for field, value in details.items():
        refuses(FULL, lambda d, f=field, v=value: person(d, "os-0001").update({f: v}), f"příbuzenství, ne {field}")


@pytest.mark.parametrize("edition", Edition)
def test_marriage_of_a_living_partner_has_no_date(edition: Edition) -> None:
    refuses(edition, lambda d: person(d, "os-0003")["couples"][0].update(marriage="1978"), "sňatek žijícího")
    refuses(edition, lambda d: family(d, "vz-000102").update(marriage="1978"), "sňatek žijícího")


def test_marriage_on_the_card_of_a_living_person_has_no_date() -> None:
    def alone(d: Json) -> None:
        person(d, "os-0001")["couples"][0].update(partner=None, marriage="2008")

    refuses(FULL, alone, "sňatek žijícího")


@pytest.mark.parametrize("edition", Edition)
def test_living_person_is_not_on_the_map(edition: Edition) -> None:
    link = HIDDEN if edition is OVERVIEW else LIVING
    refuses(edition, lambda d: d["places"][0]["groups"][0]["persons"].append(link), "žijící na mapě")


def test_living_person_is_no_news_in_overview() -> None:
    refuses(OVERVIEW, lambda d: d["news"][1].update(person=HIDDEN), "žijící v novinkách")


@pytest.mark.parametrize("kind", ["birth", "marriage", "death"])
def test_event_of_a_living_person_is_no_news(kind: str) -> None:
    refuses(FULL, lambda d: d["news"][0].update(person=LIVING, kind=kind), "žijící v novinkách")


def test_living_person_is_in_no_conflict_and_no_mention() -> None:
    refuses(FULL, lambda d: d["research"]["conflicts"][0].update(person=LIVING), "neshodné údaje žijícího")
    refuses(FULL, lambda d: d["research"]["mentions"][0].update(person=LIVING), "zmínka o žijícím")


@pytest.mark.parametrize("field", ["date", "summary", "original", "czech"])
def test_record_of_a_living_person_keeps_only_the_picture(field: str) -> None:
    refuses(FULL, lambda d: record(d, "ci-000001").update({field: "1980"}), f"nesmí mít {field}")


def test_date_of_a_record_with_a_living_person_is_not_told_by_the_others_in_it() -> None:
    def mention(d: Json) -> Json:
        return next(m for m in person(d, "os-0004")["mentions"] if m["record"] == "ci-000103")

    def listed(d: Json) -> Json:
        return next(m for m in d["research"]["mentions"] if m["record"] == "ci-000103")

    refuses(FULL, lambda d: mention(d).update(date="1984"), "datum zápisu ci-000103")
    refuses(FULL, lambda d: listed(d).update(date="1984"), "datum zápisu ci-000103")
    for field in ("about", "note", "reason"):
        refuses(FULL, lambda d, field=field: listed(d).update({field: "kovář"}), f"{field} ze zápisu ci-000103")


def test_living_person_is_not_even_considered() -> None:
    who = {"person": LIVING, "state": "rejected", "certainty": "probable", "reason": "", "reasoning": None}
    refuses(FULL, lambda d: d["research"]["mentions"][0].update(considered=[who]), "mohla být o žijícím")


@pytest.mark.parametrize("edition", Edition)
@pytest.mark.parametrize("field", ["years", "birth_place", "death_place"])
def test_living_person_in_the_tree_has_no_details(edition: Edition, field: str) -> None:
    refuses(edition, lambda d: d["tree"]["persons"][0].update({field: "1980"}), f"žijící má {field}")


@pytest.mark.parametrize("leak", [{"name": "Jan"}, {"sex": "M"}])
def test_overview_tree_box_of_a_living_person_is_anonymous(leak: Json) -> None:
    refuses(OVERVIEW, lambda d: d["tree"]["persons"][0].update(leak), "z1, z2")


def test_overview_tree_has_no_id_of_a_living_person() -> None:
    def rename(d: Json) -> None:
        text = json.dumps(d["tree"]).replace('"z1"', '"os-0001"')
        d["tree"] = json.loads(text)

    refuses(OVERVIEW, rename, "z1, z2")


def test_tree_cannot_pass_a_living_person_for_dead() -> None:
    refuses(FULL, lambda d: d["tree"]["persons"][0].update(living=False, years="* 1980"), "se neshodnou")
    refuses(OVERVIEW, lambda d: d["tree"]["persons"][0].update(living=False, name="Jan"), "nemá kartu")


_TIE = {"certainty": "documented", "preferred": True}


def test_overview_tree_drops_links_between_living_people_off_the_root_line() -> None:
    parents = json.loads(_JSON[OVERVIEW])["tree"]["parents"]
    assert _TIE | {"parent": "z2", "child": "z1"} in parents  # the line of the root stays
    refuses(OVERVIEW, lambda d: d["tree"]["parents"].append(_TIE | {"parent": "z2", "child": "z4"}), "mimo linii")
    refuses(OVERVIEW, lambda d: d["tree"]["couples"].append({"partners": ["z1", "z5"]}), "mimo linii")


def test_overview_does_not_count_living_children() -> None:
    def another_box(d: Json) -> None:
        box = by_id(d["tree"]["persons"], "z4")
        d["tree"]["persons"].append(box | {"id": "z9"})
        d["tree"]["parents"].append(_TIE | {"parent": "os-0003", "child": "z9"})

    refuses(OVERVIEW, another_box, "víc žijících dětí")
    refuses(OVERVIEW, lambda d: person(d)["siblings"].extend([HIDDEN, HIDDEN]), "víc žijících dětí")
    refuses(OVERVIEW, lambda d: person(d)["couples"][0]["children"].extend([HIDDEN, HIDDEN]), "víc žijících dětí")
    refuses(OVERVIEW, lambda d: family(d)["children"].extend([HIDDEN, HIDDEN]), "víc žijících dětí")


def test_overview_has_no_page_of_a_living_family() -> None:
    refuses(OVERVIEW, lambda d: family(d).update(partners=[HIDDEN, HIDDEN], marriage=""), "bez zemřelého partnera")


_DANGLING: list[tuple[Change, str]] = [
    (lambda d: person(d).update(father={"id": "os-0099", "name": "X", "years": "", "living": False}), "os-0099"),
    (lambda d: person(d).update(articles=["za-0003"]), "za-0003"),
    (lambda d: d["news"][0].update(article="za-0003"), "za-0003"),
    (lambda d: person(d).update(parents_family="vz-000999"), "vz-000999"),
    (lambda d: person(d)["couples"][0].update(family="vz-000999"), "vz-000999"),
    (lambda d: person(d).update(line="pj-0008"), "pj-0008"),
    (lambda d: d["ancestors"][0].update(line="pj-0008"), "pj-0008"),
    (lambda d: d["places"][0]["groups"][0].update(line="pj-0008"), "pj-0008"),
    (lambda d: person(d)["facts"][0]["sources"][0].update(record="ci-000105"), "ci-000105"),
    (lambda d: person(d)["mentions"][0].update(record="ci-000105"), "ci-000105"),
    (lambda d: family(d).update(records=["ci-000105"]), "ci-000105"),
    (lambda d: d["research"]["mentions"][0].update(record="ci-000105"), "ci-000105"),
    (lambda d: person(d).update(media=["so-000005"]), "so-000005"),
    (lambda d: record(d, "ci-000101").update(media=["so-000005"]), "so-000005"),
    (lambda d: d["site"].update(intro_image="so-000005"), "so-000005"),
    (lambda d: record(d, "ci-000101").update(source="zd-0099"), "zd-0099"),
    (lambda d: d["research"]["searches"][0].update(sources=["zd-0099"]), "zd-0099"),
    (lambda d: d["questions"][0].update(lead="st-0005"), "st-0005"),
    (lambda d: d["research"]["leads"][0].update(questions=["ot-0002"]), "ot-0002"),
    (lambda d: person(d)["research"].update(leads=["st-0005"]), "st-0005"),
    (lambda d: person(d)["research"].update(searches=["hl-0099"]), "hl-0099"),
    (lambda d: person(d)["research"].update(reasonings=["uv-0099"]), "uv-0099"),
]


@pytest.mark.parametrize(("change", "missing"), _DANGLING)
def test_link_must_lead_to_a_page_of_the_same_edition(change: Change, missing: str) -> None:
    refuses(FULL, change, f"{missing} v tomhle vydání nemá stránku")


def test_surname_of_a_mention_needs_no_line() -> None:
    mentions = json.loads(_JSON[FULL])["research"]["mentions"]
    assert "pj-0010" in {m["surname"] for m in mentions}  # only a witness has it


def test_page_and_tree_person_are_there_once() -> None:
    refuses(FULL, lambda d: d["persons"].append(person(d)), "os-0008: je ve vydání víckrát")
    refuses(FULL, lambda d: d["tree"]["persons"].append(d["tree"]["persons"][1]), "víckrát")


def test_tree_ties_need_both_ends() -> None:
    refuses(FULL, lambda d: d["tree"].update(root="os-0099"), "os-0099")
    refuses(FULL, lambda d: d["tree"]["couples"].append({"partners": ["os-0008", "os-0099"]}), "os-0099")
    refuses(OVERVIEW, lambda d: d["tree"]["parents"].append(_TIE | {"parent": "os-0008", "child": "z99"}), "z99")


def test_error_names_the_edition_and_the_first_problems() -> None:
    def many(d: Json) -> None:
        for p in d["persons"]:
            p["media"] = ["so-000001"]

    refuses(OVERVIEW, many, r"vydání prehled: .*\(a dalších \d+\)")
