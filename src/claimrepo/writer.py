"""Guarded record writes for agents.

Agents never edit files directly. Each write is checked against the whole pack
before anything is saved, stays at or below the caller's clearance, and is
stamped with who made it. Git remains the place to review and undo.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from .core import LEVELS, REFERENCE_FIELDS, SINGLE_REFERENCE_FIELDS, ClaimRepoError, load_pack, object_schema, record_files, validate_pack, validate_records, visible_graph

from .markdown import MarkdownError, _field, edit_record, read_record, write_record

# Capabilities can lead to execution, so agents may never create or change them.
CAPABILITY_TYPES = {"tool", "procedure", "skill"}
CAPABILITY_FIELDS = {"instructions_locator", "execution_mode", "runner", "risk_level", "requires_confirmation"}
SERVER_FIELDS = {"created", "updated", "created_by", "edited_by"}
FIXED_FIELDS = {"id", "type"}
ADDED = Path("knowledge") / "added"


@contextmanager
def _lock(root: Path):
    """Serialize writers on this machine. The lock lives outside the pack."""
    name = "claimrepo-" + hashlib.sha256(str(root).encode()).hexdigest()[:16] + ".lock"
    with open(Path(tempfile.gettempdir()) / name, "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try: yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield


def _save(path: Path, text: str) -> None:
    """Replace a file in one step, so a crash cannot leave half a record."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".claimrepo-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle: handle.write(text)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def _record_span(text: str, object_id: str) -> tuple[int, int]:
    """Locate one record in a file, so an edit leaves every other byte alone."""
    decoder, space = json.JSONDecoder(), re.compile(r"\s*")
    pos = space.match(text).end()
    if text[pos] == "{":
        return pos, decoder.raw_decode(text, pos)[1]
    pos = space.match(text, pos + 1).end()
    while text[pos] != "]":
        record, end = decoder.raw_decode(text, pos)
        if record.get("id") == object_id: return pos, end
        pos = space.match(text, end).end()
        if text[pos] == ",": pos = space.match(text, pos + 1).end()
    raise ClaimRepoError(f"record {object_id!r} moved; try again")


def _read(text: str) -> dict:
    return read_record(text, object_schema(), REFERENCE_FIELDS | SINGLE_REFERENCE_FIELDS)


def _render(record: dict) -> str:
    text = write_record(record, list(object_schema()["properties"]))
    if _read(text) != record: raise ClaimRepoError(f"{record.get('id')}: this record cannot be written as Markdown")
    return text


def _edit(text: str, before: dict, after: dict) -> str:
    changed = "the record changed while it was being edited; read it again"
    try:
        if _read(text) != before: raise ClaimRepoError(changed)
        result = edit_record(text, before, after)
        # Never trust the edit: what is saved has to read back as what was checked.
        if _read(result) != after: raise ClaimRepoError("this change cannot be written as Markdown")
    except MarkdownError: raise ClaimRepoError(changed) from None
    return result


def _dump(record: dict, like: str) -> str:
    if "\n" not in like:
        compact = '":"' in like
        return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":") if compact else None)
    return json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2)


class PackWriter:
    """Writes for one author type. A person at the command line may also publish,
    loosen visibility and manage capabilities; an agent may not."""

    def __init__(self, root: Path, max_audience: str, allow_public: bool = False, human: bool = False):
        self.human = human
        if max_audience == "public" and not allow_public:
            raise ClaimRepoError("writing needs --max-audience private or confidential: agent writes are not public by default")
        self.root, self.max_audience, self.allow_public = root.resolve(), max_audience, allow_public

    def _load(self) -> tuple[dict, list[dict], dict[str, dict]]:
        try:
            validate_pack(self.root)
        except ClaimRepoError:
            # The details may name records this caller is not cleared to see.
            raise ClaimRepoError("the pack on disk is not valid right now; run `claimrepo validate` and fix it before writing") from None
        manifest, raw = load_pack(self.root)
        objects = [{k: v for k, v in r.items() if k != "_source_file"} for r in raw]
        return manifest, raw, {o["id"]: o for o in visible_graph(objects, self.max_audience)}

    def _check_fields(self, fields: dict, fixed: set[str]) -> None:
        blocked = set(fields) & (fixed | SERVER_FIELDS | {"_source_file"} | (set() if self.human else CAPABILITY_FIELDS))
        if blocked: raise ClaimRepoError(f"these fields cannot be set here: {', '.join(sorted(blocked))}")

    def _check_references(self, fields: dict, visible: dict) -> None:
        for field in (REFERENCE_FIELDS | SINGLE_REFERENCE_FIELDS) & set(fields):
            value = fields[field]
            for ref in value if isinstance(value, list) else [value]:
                if ref is not None and (not isinstance(ref, str) or ref not in visible):
                    raise ClaimRepoError(f"{field}: {ref!r} is unavailable")

    def _check_visibility(self, level: object) -> None:
        if not isinstance(level, str) or level not in LEVELS: raise ClaimRepoError(f"invalid visibility {level!r}")
        if LEVELS[level] > LEVELS[self.max_audience]: raise ClaimRepoError(f"visibility {level!r} exceeds this server's visibility ceiling")
        if level == "public" and not self.allow_public:
            raise ClaimRepoError("agents cannot publish on this server; a person makes a record public")

    @staticmethod
    def _check_support(record: dict) -> None:
        if record["type"] != "claim": return
        if record.get("epistemic_status") == "observed" and not record.get("supported_by"):
            raise ClaimRepoError("an observed claim needs supported_by evidence; add the evidence first, or use 'asserted' or 'interpreted'")

    def _finish(self, manifest: dict, raw: list[dict], object_id: str) -> dict:
        objects = validate_records(self.root, manifest, raw)
        visible = {o["id"]: o for o in visible_graph(objects, self.max_audience)}
        return visible.get(object_id, {"id": object_id})

    def add(self, record: dict, author: dict) -> dict:
        if not isinstance(record, dict): raise ClaimRepoError("record must be an object")
        self._check_fields(record, set())
        # Default to the caller's own clearance: it may be repeating something it read there.
        record = {"visibility": self.max_audience, **record}
        self._check_visibility(record["visibility"])
        if not self.human and record.get("type") in CAPABILITY_TYPES: raise ClaimRepoError("agents cannot add tools, procedures or skills")
        if record.get("type") == "claim":
            for field in ("claim_text", "confidence"):
                if field not in record: raise ClaimRepoError(f"a claim needs {field}")
        today = date.today().isoformat()
        record = {**record, "created": today, "updated": today, "created_by": author}
        with _lock(self.root):
            manifest, raw, visible = self._load()
            object_id = record.get("id")
            if any(r["id"] == object_id for r in raw): raise ClaimRepoError(f"id {object_id!r} is not available")
            self._check_references(record, visible)
            # Also proves the id is a safe file name, since the schema allows only a-z, 0-9, dots and dashes.
            result = self._finish(manifest, raw + [{**record, "_source_file": "new record"}], object_id)
            self._check_support(record)
            markdown = manifest["format_version"] == 2
            path = self.root / ADDED / f"{object_id}{'.md' if markdown else '.yaml'}"
            if len(path.name) > 200: raise ClaimRepoError("id is too long")
            self._inside(path)
            if path.exists(): raise ClaimRepoError(f"id {object_id!r} is not available")
            _save(path, _render(record) if markdown else json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
        return result

    def update(self, object_id: str, changes: dict, author: dict) -> dict:
        if not isinstance(changes, dict) or not changes: raise ClaimRepoError("changes must be an object with at least one field")
        self._check_fields(changes, FIXED_FIELDS)
        if "visibility" in changes: self._check_visibility(changes["visibility"])
        with _lock(self.root):
            manifest, raw, visible = self._load()
            if object_id not in visible: raise ClaimRepoError(f"object {object_id!r} is unavailable")
            index = next(i for i, r in enumerate(raw) if r["id"] == object_id)
            source, current = raw[index]["_source_file"], {k: v for k, v in raw[index].items() if k != "_source_file"}
            if not self.human and current["type"] in CAPABILITY_TYPES: raise ClaimRepoError("agents cannot change tools, procedures or skills")
            if current["type"] == "status_event": raise ClaimRepoError("status events are history and cannot be changed; add a new one")
            if current["visibility"] == "public" and not self.allow_public:
                raise ClaimRepoError("this record is public and agents cannot change public records on this server; add a new claim that lists it under supersedes")
            if not self.human and "visibility" in changes and LEVELS[changes["visibility"]] < LEVELS[current["visibility"]]:
                raise ClaimRepoError("agents cannot make a record more visible; a person has to do that")
            self._check_references(changes, visible)
            updated = dict(current)
            for field, value in changes.items():
                if field in SINGLE_REFERENCE_FIELDS and current.get(field) and current[field] not in visible:
                    raise ClaimRepoError(f"{field} cannot be changed at this clearance")
                if field in REFERENCE_FIELDS:
                    if value is not None and not isinstance(value, list): raise ClaimRepoError(f"{field} must be a list")
                    # Keep links the caller cannot see instead of silently deleting them.
                    hidden = [ref for ref in current.get(field, []) if ref not in visible]
                    value = list(value or []) + hidden or None
                if value is None: updated.pop(field, None)
                else: updated[field] = value
            if updated == current: raise ClaimRepoError("nothing to change")
            updated.update(updated=date.today().isoformat(), edited_by=author)
            raw[index] = {**updated, "_source_file": source}
            result = self._finish(manifest, raw, object_id)
            self._check_support(updated)
            path = self.root / source
            self._inside(path)
            with open(path, encoding="utf-8", newline="") as handle: text = handle.read()
            if manifest["format_version"] == 2:
                _save(path, _edit(text, current, updated))
                return result
            start, end = _record_span(text, object_id)
            if json.loads(text[start:end]) != current: raise ClaimRepoError("the record changed while it was being edited; read it again")
            _save(path, text[:start] + _dump(updated, text[start:end]) + text[end:])
        return result

    def _inside(self, path: Path) -> None:
        if path.is_symlink() or self.root not in path.resolve().parents:
            raise ClaimRepoError("records can only be written inside the pack")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)


def convert(root: Path) -> int:
    """Turn a format 1 pack (JSON lists) into format 2 (one Markdown file per record).

    Needs every record file committed, so Git can undo it.
    """
    root = root.resolve()
    with _lock(root):
        before = validate_pack(root)
        manifest, raw = load_pack(root)
        if manifest["format_version"] == 2: raise ClaimRepoError("this pack already uses Markdown")
        old = record_files(root, ".yaml")
        names = [str(path.relative_to(root)) for path in (*old, root / "claimrepo.yaml")]
        if _git(root, "ls-files", "--error-unmatch", "--", *names).returncode or _git(root, "status", "--porcelain", "--", *names).stdout.strip():
            raise ClaimRepoError("commit the pack to Git first, so you can undo the conversion")
        new = {}
        for record in raw:
            source = Path(record.pop("_source_file"))
            folder = source.parent if source.stem == record["id"] else source.parent / source.stem
            new[root / folder / f"{record['id']}.md"] = _render(record)
        for path in new:
            if root not in path.resolve().parents or path.exists(): raise ClaimRepoError(f"{path.relative_to(root)} already exists")
        if record_files(root, ".md"): raise ClaimRepoError("move the .md files out of knowledge/ and work/ first; format 2 reads them as records")
        for path, text in new.items(): _save(path, text)
        for path in old: path.unlink()
        fields = {**manifest, "format_version": 2}
        _save(root / "claimrepo.yaml", "".join(line + "\n" for key, value in fields.items() for line in _field(key, value)))
        if validate_pack(root) != before: raise ClaimRepoError("the converted pack differs from the original; undo it with Git and report this")
        return len(new)
