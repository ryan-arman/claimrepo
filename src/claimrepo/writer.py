"""Guarded record writes for agents, and suggestions that wait for a person.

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

from .core import FORMATS, LEVELS, REFERENCE_FIELDS, SINGLE_REFERENCE_FIELDS, ClaimRepoError, load_pack, object_schema, record_files, validate_pack, validate_records, visible_graph
from .markdown import MarkdownError, _field, edit_record, read_record, write_record
from .suggestions import SUGGESTIONS, find_suggestion, read_suggestion, suggestion_files, write_suggestion

# Capabilities can lead to execution, so agents may never create or change them.
CAPABILITY_TYPES = {"tool", "procedure", "skill"}
CAPABILITY_FIELDS = {"instructions_locator", "execution_mode", "runner", "risk_level", "requires_confirmation"}
SERVER_FIELDS = {"created", "updated", "created_by", "edited_by", "reviewed_by"}
FIXED_FIELDS = {"id", "type"}
ADDED = Path("knowledge") / "added"
MAX_WAITING = 200  # stops a looping agent from filling the disk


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


def _fingerprint(record: dict) -> str:
    """Tells whether a record is still the one a suggestion was made about."""
    record = {key: value for key, value in record.items() if key != "_source_file"}
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _dump(record: dict, like: str) -> str:
    if "\n" not in like:
        compact = '":"' in like
        return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":") if compact else None)
    return json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2)


class PackWriter:
    """Writes for one author type. A person at the command line may also publish,
    loosen visibility and manage capabilities; an agent may not. An agent may
    suggest the first two, because a person decides."""

    def __init__(self, root: Path, max_audience: str, allow_public: bool = False, human: bool = False, suggesting: bool = False):
        self.human, self.suggesting = human, suggesting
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

    def _new(self, raw: list[dict], visible: dict, record: dict, author: dict) -> dict:
        """The stamped record, if this caller may add it. Saves nothing."""
        if not isinstance(record, dict): raise ClaimRepoError("record must be an object")
        self._check_fields(record, set())
        # Default to the caller's own clearance: it may be repeating something it read there.
        record = {"visibility": self.max_audience, **record}
        self._check_visibility(record["visibility"])
        if not self.human and record.get("type") in CAPABILITY_TYPES: raise ClaimRepoError("agents cannot add tools, procedures or skills")
        if record.get("type") == "claim":
            for field in ("claim_text", "confidence"):
                if field not in record: raise ClaimRepoError(f"a claim needs {field}")
        if any(r["id"] == record.get("id") for r in raw): raise ClaimRepoError(f"id {record.get('id')!r} is not available")
        self._check_references(record, visible)
        today = date.today().isoformat()
        return {**record, "created": today, "updated": today, "created_by": author}

    def _changed(self, raw: list[dict], visible: dict, object_id: str, changes: dict, author: dict) -> tuple[int, dict, dict]:
        """(position, record now, record after), if this caller may change it. Saves nothing."""
        if not isinstance(changes, dict) or not changes: raise ClaimRepoError("changes must be an object with at least one field")
        self._check_fields(changes, FIXED_FIELDS)
        if "visibility" in changes: self._check_visibility(changes["visibility"])
        if object_id not in visible: raise ClaimRepoError(f"object {object_id!r} is unavailable")
        index = next(i for i, r in enumerate(raw) if r["id"] == object_id)
        current = {k: v for k, v in raw[index].items() if k != "_source_file"}
        if not self.human and current["type"] in CAPABILITY_TYPES: raise ClaimRepoError("agents cannot change tools, procedures or skills")
        if current["type"] == "status_event": raise ClaimRepoError("status events are history and cannot be changed; add a new one")
        if current["visibility"] == "public" and not self.allow_public:
            raise ClaimRepoError("this record is public and agents cannot change public records on this server; add a new claim that lists it under supersedes")
        if not self.human and not self.suggesting and "visibility" in changes and LEVELS[changes["visibility"]] < LEVELS[current["visibility"]]:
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
        # Whoever reviewed the old version has not seen this one.
        updated.pop("reviewed_by", None)
        updated.update(updated=date.today().isoformat(), edited_by=author)
        return index, current, updated

    def _new_path(self, manifest: dict, object_id: str) -> Path:
        path = self.root / ADDED / f"{object_id}{FORMATS[manifest['format_version']]}"
        if len(path.name) > 200: raise ClaimRepoError("id is too long")
        self._inside(path)
        if path.exists(): raise ClaimRepoError(f"id {object_id!r} is not available")
        return path

    @staticmethod
    def _new_text(manifest: dict, record: dict) -> str:
        return _render(record) if manifest["format_version"] == 2 else json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2) + "\n"

    def _edited_text(self, manifest: dict, path: Path, current: dict, updated: dict) -> str:
        self._inside(path)
        with open(path, encoding="utf-8", newline="") as handle: text = handle.read()
        if manifest["format_version"] == 2: return _edit(text, current, updated)
        start, end = _record_span(text, current["id"])
        if json.loads(text[start:end]) != current: raise ClaimRepoError("the record changed while it was being edited; read it again")
        return text[:start] + _dump(updated, text[start:end]) + text[end:]

    def add(self, record: dict, author: dict) -> dict:
        with _lock(self.root):
            manifest, raw, visible = self._load()
            record = self._new(raw, visible, record, author)
            # Also proves the id is a safe file name, since the schema allows only a-z, 0-9, dots and dashes.
            result = self._finish(manifest, raw + [{**record, "_source_file": "new record"}], record.get("id"))
            self._check_support(record)
            _save(self._new_path(manifest, record["id"]), self._new_text(manifest, record))
        return result

    def update(self, object_id: str, changes: dict, author: dict) -> dict:
        with _lock(self.root):
            manifest, raw, visible = self._load()
            index, current, updated = self._changed(raw, visible, object_id, changes, author)
            source = raw[index]["_source_file"]
            raw[index] = {**updated, "_source_file": source}
            result = self._finish(manifest, raw, object_id)
            self._check_support(updated)
            _save(self.root / source, self._edited_text(manifest, self.root / source, current, updated))
        return result

    def _plan(self, manifest: dict, raw: list[dict], visible: dict, add: list, object_id: str | None, changes: dict | None, author: dict) -> tuple[list[dict], tuple | None]:
        """Check a whole suggestion as one step: new records first, so the change can cite them."""
        if not isinstance(add, list) or (not add and object_id is None): raise ClaimRepoError("suggest a change to a record, new records to add, or both")
        if (object_id is None) != (changes is None): raise ClaimRepoError("id and changes go together")
        raw, visible, new = list(raw), dict(visible), []
        # New records may cite each other, so every id is known before any is checked.
        known = {**visible, **{r["id"]: r for r in add if isinstance(r, dict) and isinstance(r.get("id"), str) and not any(o["id"] == r["id"] for o in raw)}}
        for record in add:
            record = self._new(raw, known, record, author)
            new.append(record)
            raw.append({**record, "_source_file": "new record"})
        change = None
        if object_id is not None:
            index, current, updated = self._changed(raw[:len(raw) - len(new)], {**known, **visible}, object_id, changes, author)
            change = (raw[index]["_source_file"], current, updated)
            raw[index] = {**updated, "_source_file": change[0]}
        self._finish(manifest, raw, "")
        for record in (*new, *([change[2]] if change else [])): self._check_support(record)
        return new, change

    def suggest(self, reason: str, author: dict, add: list | None = None, object_id: str | None = None, changes: dict | None = None) -> str:
        """Save a suggestion for a person to accept or reject. No record changes."""
        if not isinstance(reason, str) or not reason.strip(): raise ClaimRepoError("give a reason, so a person can decide")
        with _lock(self.root):
            manifest, raw, visible = self._load()
            new, change = self._plan(manifest, raw, visible, [] if add is None else add, object_id, changes, author)
            item = {"suggested": date.today().isoformat(), "by": author, "clearance": self.max_audience, "reason": reason.replace("\r\n", "\n").strip()}
            if change:
                _, current, updated = change
                item.update(record=object_id, based_on=_fingerprint(current),
                            changes={key: updated.get(key) for key in {**current, **updated} if key not in SERVER_FIELDS and current.get(key) != updated.get(key)})
            if new: item["add"] = [{key: value for key, value in record.items() if key not in SERVER_FIELDS} for record in new]
            waiting = suggestion_files(self.root)
            if len(waiting) >= MAX_WAITING: raise ClaimRepoError(f"{len(waiting)} suggestions are already waiting; a person has to review them first")
            for path in waiting:
                try: other = read_suggestion(path)
                except ClaimRepoError: continue
                if all(other.get(key) == item.get(key) for key in ("record", "changes", "add")): raise ClaimRepoError("this is already waiting for a person to review")
            text = write_suggestion(item)
            name = f"{item['suggested']}-{(object_id or new[0]['id'])[:120]}"
            path = next(p for n in range(1, MAX_WAITING + 2) if not (p := self.root / SUGGESTIONS / f"{name}{f'-{n}' if n > 1 else ''}.md").exists())
            self._inside(path)
            _save(path, text)
        return path.stem

    def accept(self, suggestion_id: str, person: dict, shown: dict | None = None) -> list[str]:
        """Apply a suggestion exactly as it was shown, checked again against the pack as it is now."""
        with _lock(self.root):
            path = find_suggestion(self.root, suggestion_id)
            self._inside(path)
            item = read_suggestion(path)
            if shown and {**item, "add": item.get("add", []), "changes": item.get("changes", {})} != {**{key: shown[key] for key in item if key in shown}, "add": shown["add"], "changes": {c["field"]: c["new"] for c in shown["changes"]}}:
                raise ClaimRepoError("this suggestion was edited while you were reading it; review it again")
            manifest, raw, visible = self._load()
            if item.get("record"):
                current = next((r for r in raw if r["id"] == item["record"]), None)
                if current is None or _fingerprint(current) != item.get("based_on"):
                    raise ClaimRepoError(f"{item['record']} has changed since this was suggested; reject it and ask for a new one")
            new, change = self._plan(manifest, raw, visible, item.get("add", []), item.get("record"), item.get("changes"), item["by"])
            new = [{**record, "reviewed_by": person} for record in new]
            writes = [(self._new_path(manifest, record["id"]), self._new_text(manifest, record)) for record in new]
            if change:
                source, current, updated = change
                updated = {**updated, "reviewed_by": person}
                writes.append((self.root / source, self._edited_text(manifest, self.root / source, current, updated)))
            for target, text in writes: _save(target, text)
            path.unlink()
        return [record["id"] for record in new] + ([item["record"]] if change else [])

    def reject(self, suggestion_id: str) -> None:
        with _lock(self.root):
            path = find_suggestion(self.root, suggestion_id)
            self._inside(path)
            path.unlink()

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
