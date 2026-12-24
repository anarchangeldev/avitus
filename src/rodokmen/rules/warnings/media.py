"""Warnings about stored files: one that is not on this disk, and one with another content than its record says."""

from collections.abc import Iterator

from rodokmen.model.common import MediaFile
from rodokmen.model.kinds import EntityKind
from rodokmen.project import Project
from rodokmen.rules.warnings.base import ResearchWarning, WarningRule, each
from rodokmen.storage.store import Store
from rodokmen.write.media_hashes import MediaHashes


def _media_missing(store: Store, project: Project) -> Iterator[ResearchWarning]:
    """A clone has none of the scans that are not in git: that is said once, not for each of them."""
    files = list(each(store, EntityKind.MEDIA, MediaFile))
    missing = [m for m in files if not (project.root / m.path).is_file()]
    scans = [m for m in missing if m.disk_only]
    if scans and len(scans) == sum(m.disk_only for m in files):
        yield ResearchWarning(
            rule="media_missing",
            ids=(),
            message=f"celé snímky, které nejsou v gitu, na tomhle disku chybí všechny: {len(scans)} "
            f"({sum(m.size for m in scans) / 1000**2:.0f} MB)",
            hint="na novém klonu je to v pořádku; snímky jsou na původním počítači a v archivu (origin)",
        )
        missing = [m for m in missing if not m.disk_only]
    for media in missing:
        yield ResearchWarning(
            rule="media_missing",
            ids=(media.id,),
            message=f"{media.id}: soubor {media.path} na disku chybí",
            hint=f"vrať ho na místo, nebo ho znovu ulož z {media.origin}"
            if media.disk_only
            else f"vrať ho na místo: git checkout -- '{media.path}'",
        )


def _media_changed(store: Store, project: Project) -> Iterator[ResearchWarning]:
    hashes = MediaHashes(project.root)
    for media in each(store, EntityKind.MEDIA, MediaFile):
        try:
            same = hashes.of(media.path) == media.sha256
        except FileNotFoundError:
            continue  # `media_missing`
        except OSError:
            same = False
        if not same:
            yield ResearchWarning(
                rule="media_changed",
                ids=(media.id,),
                message=f"{media.id}: soubor {media.path} má na disku jiný obsah, než říká záznam, nebo nejde přečíst",
                hint=f"vrať původní soubor; je-li nový správně, oprav sha256 a size: rodokmen edit {media.id}",
            )
    hashes.save()


MEDIA_RULES: tuple[tuple[str, WarningRule], ...] = (
    ("media_missing", _media_missing),
    ("media_changed", _media_changed),
)
