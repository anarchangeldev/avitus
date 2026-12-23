from rodokmen.gedcom.contacts import CONTACT_TAGS
from rodokmen.gedcom.events import EVENT_TAGS, OTHER_EVENT_TAGS, event_kind


def test_event_kind() -> None:
    assert event_kind("BIRT", None) == ("BIRT", None)
    assert event_kind("EVEN", "Vojna") == ("EVEN", "Vojna")
    assert event_kind("CREM", None) == ("EVEN", "kremace")
    assert event_kind("CENS", "soupis 1890") == ("EVEN", "sčítání lidu – soupis 1890")
    assert event_kind("ANUL", "církevní") == ("EVEN", "anulování sňatku – církevní")
    assert event_kind("_MILT", "vojna") == ("EVEN", "vojna")
    assert event_kind("_MILT", None) == ("EVEN", "_MILT")
    assert event_kind("", None) == ("EVEN", None)
    assert len(EVENT_TAGS) == 20 and not EVENT_TAGS & OTHER_EVENT_TAGS and not CONTACT_TAGS & OTHER_EVENT_TAGS
