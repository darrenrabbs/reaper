"""Backup copies: folders that are copies of another folder, kept "just in case".

Tools and people copy a whole folder before a risky change (NoteVault-before-style,
Project-backup, a "safety-copies" folder of dated copies) and rarely delete the old ones.
This finds groups of such copies, keeps the newest of each group, and offers the older ones
as one suggestion that asks first. Each is sized by what deleting it really frees, since a
copy can be an APFS clone that shares its data.
"""

import os
import re
from pathlib import Path

from .fmt import clean, human
from .runner import Runner

COPY_WORDS = re.compile(r"(?i)(before|backup|bak|safety|snapshot|copy|old|\d{4}-\d{2}-\d{2})")
HOLDER = re.compile(r"(?i)(copies|backups|snapshots)$")
SKIP = {"Library", "Applications", "Pictures", "Music", "Movies", "Public"}
SEPARATORS = "-_ ."


def _dirs(folder: Path) -> list[Path]:
    try:
        return [Path(e.path) for e in os.scandir(folder)
                if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return []


def _mtime(path: Path) -> float:
    try:
        return path.stat(follow_symlinks=False).st_mtime
    except OSError:
        return 0.0


def groups(home: Path) -> list[tuple[str, str, Path, list[Path]]]:
    """(id, label, the copy kept, the older copies) for each group of two or more copies in
    your home folder: the dated copies inside a "...-copies" or "...-backups" folder, and
    folders beside an original named after it with a copy word, such as NoteVault-before-x."""
    top = [p for p in _dirs(home) if p.name not in SKIP]
    found = []
    for holder in top:
        if HOLDER.search(holder.name):
            kids = [p for p in _dirs(holder) if COPY_WORDS.search(p.name)]
            if len(kids) >= 2:
                kids.sort(key=_mtime)
                found.append(("copies:%s" % holder, holder.name, kids[-1], kids[:-1]))
    names = {p.name for p in top}
    for original in top:
        if COPY_WORDS.search(original.name) or HOLDER.search(original.name):
            continue
        kids = [p for p in top if p != original and p.name.startswith(original.name)
                and len(p.name) > len(original.name) and p.name[len(original.name)] in SEPARATORS
                and COPY_WORDS.search(p.name[len(original.name):]) and not HOLDER.search(p.name)]
        if len(kids) >= 2 and original.name in names:
            kids.sort(key=_mtime)
            found.append(("copies:%s" % original, "copies of %s" % original.name, kids[-1], kids[:-1]))
    return found


def suggestions(runner: Runner, home: Path):
    from .space import Suggestion, sizes_kb
    found = groups(home)
    size = sizes_kb(runner, [p for _, _, _, older in found for p in older])
    out = []
    for sid, label, kept, older in found:
        lines = ["%s · %s" % (clean(p.name), human(size.get(str(p), 0))) for p in reversed(older)]
        shown = lines[:10] + (["and %d more" % (len(lines) - 10)] if len(lines) > 10 else [])
        out.append(Suggestion(
            id=sid, kind="delete", kb=sum(size.get(str(p), 0) for p in older), category="files",
            label="%s · %d older copies, keeping the newest" % (clean(label), len(older)),
            detail="Copies of a folder made before changes to it. Deleted for good, not moved to the Bin. "
                   "Kept: %s and the folder itself.\n%s" % (clean(kept.name), "\n".join(shown)),
            paths=[str(p) for p in older]))
    return out


def still_deletable(path: Path, home: Path, item_id: str) -> str | None:
    """Why a copy offered under item_id must not be deleted now, or None if it may be."""
    if os.path.islink(path) or not os.path.isdir(path):
        return "it is no longer a folder"
    if os.path.realpath(path) != str(path):
        return "its path goes through a link"
    for sid, _, kept, older in groups(home):
        if sid == item_id:
            if path in older:
                return None
            if path == kept:
                return "it is now the newest copy"
    return "it is no longer one of the older copies"
