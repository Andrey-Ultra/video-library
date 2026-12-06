"""Read saved evidence without requiring the machine that produced it."""

from pathlib import Path, PurePosixPath, PureWindowsPath

from . import media
from .config import parse_config
from .signatures import stage_signatures


def read_compatibility(config, saved):
    expected = stage_signatures(config)
    preserved = set()
    if saved:
        # Local runtime versions/availability matter when producing evidence,
        # not when browsing it. Explicit indexing still uses strict signatures.
        # Only trust saved signatures while evidence-producing settings agree.
        def neutral(_):
            return "saved-runtime"

        requested = stage_signatures(config, version_lookup=neutral)
        original = stage_signatures(parse_config(saved), version_lookup=neutral)
        preserved = {name for name in expected if requested[name] == original[name]}

    def signatures(video):
        return {**expected, **{s["name"]: s["signature"] for s in video["stages"] if s["name"] in preserved}}

    return signatures


def portable_path(value):
    return PureWindowsPath(value) if "\\" in value or PureWindowsPath(value).drive else PurePosixPath(value)


class SourcePaths:
    def __init__(self, folder, db):
        self.folder = folder
        row = db.execute("SELECT value FROM settings WHERE key='source_root'").fetchone()
        paths = [portable_path(r[0]) for r in db.execute("SELECT path FROM videos WHERE present=1")]
        self.root = portable_path(row[0]) if row else None
        if self.root is None and paths:
            # Legacy indexes stored absolute paths. Prefer the actual folder name
            # within their common ancestor, including indexes with nested footage.
            common = paths[0].parent
            while common != common.parent and not all(p.is_relative_to(common) for p in paths):
                common = common.parent
            self.root = next((p for p in (common, *common.parents) if p.name == folder.name), common)

    def resolve(self, value):
        path = portable_path(value)
        if self.root is not None and path.is_relative_to(self.root):
            relative = path.relative_to(self.root)
            if ".." not in relative.parts:
                candidate = self.folder.joinpath(*relative.parts)
                if candidate.resolve().is_relative_to(self.folder):
                    return str(candidate)
        return value


def source_changes(store, videos):
    present = {v["id"] for v in videos}
    has_locations = store.db.execute("SELECT 1 FROM sqlite_master WHERE name='file_locations'").fetchone()
    locations = [dict(r) for r in store.db.execute("SELECT * FROM file_locations")] if has_locations else []
    known, changed = set(), set()
    for row in locations:
        if row["video_id"] not in present:
            continue
        path = Path(store.source_path(row["path"]))
        known.add(str(path))
        try:
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (row["size"], row["mtime_ns"]):
                changed.add(row["video_id"])
        except OSError:
            changed.add(row["video_id"])
    for video in videos:
        path = Path(video["path"])
        known.add(str(path))
        if not path.is_file():
            changed.add(video["id"])
        elif not locations and len(video["fingerprint"]) == 64:
            if media.fingerprint(path) != video["fingerprint"]:
                changed.add(video["id"])
    added = sorted(str(p) for p in media.discover(store.folder) if str(p) not in known)
    return {"added": added, "changed_video_ids": sorted(changed)}
