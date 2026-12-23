"""Stable UIDs of entities for exports (GEDCOM): the same entity of a project always gets the same one."""

from uuid import UUID, uuid5

from rodokmen.model.ids import EntityId


def entity_uid(namespace: UUID, id: EntityId) -> UUID:
    """`namespace` is the project's `uid_namespace`, so two projects never share a UID."""
    return uuid5(namespace, str(id))
