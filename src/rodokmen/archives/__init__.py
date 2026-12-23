"""Archive adapters: one module per portal, all behind the `Adapter` interface (design § 8).
browser.py serves the portals that are read only in a browser.

A new adapter adds one import and one entry here; the key is its `name`, the portal name used by the commands.
"""

from rodokmen.archives.anno import AnnoAdapter
from rodokmen.archives.aron import AronAdapter
from rodokmen.archives.base import Adapter
from rodokmen.archives.kramerius import KrameriusAdapter
from rodokmen.archives.matricula import MatriculaAdapter
from rodokmen.archives.nacr import NacrAdapter
from rodokmen.archives.portafontium import PortaFontiumAdapter
from rodokmen.archives.soal import SoalAdapter

_ADAPTERS: tuple[Adapter, ...] = (
    AronAdapter(),
    PortaFontiumAdapter(),
    SoalAdapter(),
    NacrAdapter(),
    MatriculaAdapter(),
    AnnoAdapter(),
    KrameriusAdapter(),
)
ADAPTERS: dict[str, Adapter] = {a.name: a for a in _ADAPTERS}
