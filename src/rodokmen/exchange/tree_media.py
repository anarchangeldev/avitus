"""Files of a tree (`OBJE`, photos of a Family Tree Builder backup) as `MediaFile` drafts of the import."""

import re
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from rodokmen.exchange.foreign import foreign_text
from rodokmen.gedcom.tree import GedMedia
from rodokmen.model.common import MediaFile
from rodokmen.model.enums import MediaKind
from rodokmen.model.kinds import EntityKind
from rodokmen.storage.store import Store
from rodokmen.write.finding import Draft
from rodokmen.write.media import media_draft

_DRIVE = re.compile(r"^[A-Za-z]:")


class TreeMedia:
    """Finds the files in one folder of the project; they are not copied. A file the database has keeps its ID."""

    def __init__(self, store: Store, folder: str | None) -> None:
        self._root = store.root
        self._folder = None if folder is None else store.root / folder
        self._ref_of_path: dict[Path, str] = {}
        self._ref_of_sha: dict[str, str] = {}
        if self._folder is not None:
            stored = (m for m in store.iter(EntityKind.MEDIA) if isinstance(m, MediaFile))
            self._ref_of_sha = {m.sha256: str(m.id) for m in stored}
        self.drafts: list[Draft] = []
        self.missing = 0  # references without a file

    def refs(self, media: Iterable[GedMedia]) -> list[str]:
        """IDs of the files, or the keys of their drafts, each once."""
        found: dict[str, None] = {}
        for item in media:
            path = self._find(item.file)
            if path is None:
                self.missing += 1
            else:
                found[self._ref(path, item.title)] = None
        return list(found)

    def _ref(self, path: Path, title: str | None) -> str:
        if path in self._ref_of_path:
            return self._ref_of_path[path]
        draft = media_draft(
            self._root,
            path,
            MediaKind.TREE_EXPORT,
            found=foreign_text(title) if title else None,
            why=None,
            derived_from=None,
            region=None,
            publish=False,
        )
        assert isinstance(draft.data, dict)
        sha256 = str(draft.data["sha256"])
        if sha256 not in self._ref_of_sha:
            key = f"@so_{len(self.drafts) + 1}"
            self.drafts.append(Draft(kind=draft.kind, key=key, data=draft.data))
            self._ref_of_sha[sha256] = key
        self._ref_of_path[path] = self._ref_of_sha[sha256]
        return self._ref_of_path[path]

    def _find(self, file: str) -> Path | None:
        """The file under its relative path, else under its bare name: the tree knows the path on the computer (or
        the address) it was exported from. Nothing outside the folder is ever taken."""
        if self._folder is None:
            return None
        if file.lower().startswith(("http://", "https://", "file://")):
            file = unquote(urlsplit(file).path)
        parts = [part for part in _DRIVE.sub("", file).replace("\\", "/").split("/") if part not in ("", ".")]
        if not parts:
            return None
        candidates = [] if ".." in parts else [self._folder.joinpath(*parts)]
        candidates += [self._folder / parts[-1]] if parts[-1] != ".." else []
        return next((path for path in candidates if path.is_file()), None)
