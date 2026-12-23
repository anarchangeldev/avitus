from uuid import UUID, uuid5

from rodokmen.model.ids import PersonId, SourceId
from rodokmen.model.uids import entity_uid


def test_uid_is_stable_and_project_scoped() -> None:
    a, b = UUID(int=1), UUID(int=2)
    assert entity_uid(a, PersonId("os-0001")) == entity_uid(a, PersonId("os-0001"))
    assert entity_uid(a, PersonId("os-0001")) != entity_uid(b, PersonId("os-0001"))
    assert entity_uid(a, PersonId("os-0001")) != entity_uid(a, SourceId("zd-0001"))


def test_uid_is_uuid5_of_the_entity_id() -> None:
    """The formula is a contract: exported UIDs must not change between versions of the app."""
    assert entity_uid(UUID(int=1), PersonId("os-0001")) == uuid5(UUID(int=1), "os-0001")
