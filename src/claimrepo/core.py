from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

from .markdown import MarkdownError, read_fields, read_record

REFERENCE_FIELDS = {"supported_by", "derived_from", "supersedes", "contradicts", "related", "repositories", "objectives", "dependencies", "outputs"}
AUTHOR_FIELDS = ("created_by", "edited_by", "reviewed_by")
SINGLE_REFERENCE_FIELDS = {"organization", "project", "subject", "source_ref", "event_for"}

TASK_STATES = ("proposed", "ready", "in_progress", "blocked", "completed", "cancelled")
LEVELS = {"public": 0, "private": 1, "confidential": 2}


FORMATS = {1: ".yaml", 2: ".md"}  # 1: JSON lists of records. 2: one Markdown file per record.
MANIFEST_SCHEMA = {"properties": {key: {"type": "string"} for key in ("pack_id", "title", "schema_repository")}}


class ClaimRepoError(Exception):
    pass


def object_schema() -> dict:
    return json.loads((Path(__file__).resolve().parent / "schemas" / "object.schema.json").read_text(encoding="utf-8"))


def read_manifest(root: Path) -> dict:
    path = root / "claimrepo.yaml"
    if not path.is_file(): raise ClaimRepoError(f"{root}: not a knowledge pack (no claimrepo.yaml)")
    text = path.read_text(encoding="utf-8")
    if text.lstrip().startswith("{"): manifest = _read_json_yaml(path)
    else:
        try: manifest = read_fields(text, MANIFEST_SCHEMA)
        except MarkdownError as exc: raise ClaimRepoError(f"{path}: {exc}") from exc
    version = manifest.get("format_version")
    if isinstance(version, bool) or version not in FORMATS:
        raise ClaimRepoError(f"{path}: format_version must be {' or '.join(map(str, FORMATS))}")
    return manifest


def record_files(root: Path, suffix: str) -> list[Path]:
    """Files that hold records. READMEs and hidden folders are left alone."""
    found = (path for folder in ("knowledge", "work") for path in sorted((root / folder).rglob("*" + suffix)))
    return [path for path in found if suffix != ".md" or (path.name.lower() != "readme.md" and not any(part.startswith(".") for part in path.relative_to(root).parts))]


def _read_json_yaml(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ClaimRepoError(f"{path}: expected JSON-compatible YAML: {exc.msg} at line {exc.lineno}, column {exc.colno}") from exc


def load_pack(root: Path) -> tuple[dict, list[dict]]:
    root = root.resolve()
    manifest = read_manifest(root)
    if manifest["format_version"] == 2: return manifest, _load_markdown(root)
    objects = []
    for path in record_files(root, ".yaml"):
        payload = _read_json_yaml(path)
        records = payload if isinstance(payload, list) else [payload]
        for record in records:
            if not isinstance(record, dict):
                raise ClaimRepoError(f"{path}: each record must be a mapping")
            objects.append({**record, "_source_file": str(path.relative_to(root))})
    return manifest, objects


def _load_markdown(root: Path) -> list[dict]:
    if record_files(root, ".yaml"): raise ClaimRepoError(f"{root}: format 2 keeps records in .md files, but there are still .yaml records")
    schema, links = object_schema(), REFERENCE_FIELDS | SINGLE_REFERENCE_FIELDS
    objects, errors = [], []
    for path in record_files(root, ".md"):
        source = str(path.relative_to(root))
        try: record = read_record(path.read_text(encoding="utf-8"), schema, links)
        except (MarkdownError, UnicodeDecodeError) as exc:
            errors.append(f"{source}: {exc}")
            continue
        # Links between notes go by file name, so the name has to be the id.
        if record.get("id") != path.stem: errors.append(f"{source}: the file name has to match the id {record.get('id')!r}")
        objects.append({**record, "_source_file": source})
    if errors: raise ClaimRepoError("validation failed:\n- " + "\n- ".join(errors))
    return objects


def _check(value, schema, path):
    allowed = {"type", "required", "additionalProperties", "properties", "items", "enum", "pattern", "minLength", "minimum", "maximum", "format", "$schema", "title"}
    unknown = set(schema) - allowed
    if unknown:
        raise ClaimRepoError(f"schema uses unsupported keywords at {path}: {sorted(unknown)}")
    typ = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "number": (int, float), "boolean": bool}
    if typ and (not isinstance(value, types[typ]) or (typ == "number" and isinstance(value, bool))):
        return [f"{path}: expected {typ}, got {type(value).__name__}"]
    errors = []
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} is not one of {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0): errors.append(f"{path}: must not be empty")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value): errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if schema.get("format") == "date":
            try: date.fromisoformat(value)
            except ValueError: errors.append(f"{path}: {value!r} is not an ISO date")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", value): errors.append(f"{path}: below minimum")
        if value > schema.get("maximum", value): errors.append(f"{path}: above maximum")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value): errors += _check(item, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value: errors.append(f"{path}: missing required field {key!r}")
        if schema.get("additionalProperties") is False:
            for key in set(value) - set(props): errors.append(f"{path}: unsupported field {key!r}")
        for key, item in value.items():
            if key in props: errors += _check(item, props[key], f"{path}.{key}")
    return errors


def validate_pack(root: Path, schema_path: Path | None = None) -> list[dict]:
    manifest, raw = load_pack(root)
    return validate_records(root, manifest, raw, schema_path)


def validate_records(root: Path, manifest: dict, raw: list[dict], schema_path: Path | None = None) -> list[dict]:
    schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path else object_schema()
    errors, clean, by_id = [], [], {}
    for raw_obj in raw:
        obj = {k: v for k, v in raw_obj.items() if k != "_source_file"}
        source = raw_obj["_source_file"]
        errors += _check(obj, schema, source)
        oid = obj.get("id")
        if oid in by_id: errors.append(f"{source}: duplicate id {oid!r}; first seen in {by_id[oid]}")
        else: by_id[oid] = source
        for field in AUTHOR_FIELDS:
            author = obj.get(field)
            if isinstance(author, dict) and author.get("kind") in ("human", "agent"):
                needed = ("id",) if author["kind"] == "agent" else ("name", "email", "id")
                if not any(author.get(key) for key in needed): errors.append(f"{source}.{field}: {author['kind']} needs {' or '.join(needed)}")
        clean.append(obj)
    ids = set(by_id)
    for obj in clean:
        for field in REFERENCE_FIELDS:
            for ref in obj.get(field, []):
                if field == "contradicts" and ref == obj.get("id"): errors.append(f"{ref}.contradicts: a record cannot contradict itself")
                if ref not in ids: errors.append(f"{obj.get('id')}.{field}: broken relationship to {ref!r}")
        for field in SINGLE_REFERENCE_FIELDS:
            ref = obj.get(field)
            if ref and ref not in ids: errors.append(f"{obj.get('id')}.{field}: broken relationship to {ref!r}")
        if obj.get("type") == "task" and obj.get("status") not in TASK_STATES:
            errors.append(f"{obj.get('id')}.status: invalid task lifecycle state {obj.get('status')!r}; use one of {', '.join(TASK_STATES)}")
    if errors: raise ClaimRepoError("validation failed:\n- " + "\n- ".join(errors))
    return sorted(clean, key=lambda x: x["id"])


def _references(obj: dict) -> set[str]:
    # A flagged conflict is a review note. It must not hide or reveal either record.
    refs = {ref for field in REFERENCE_FIELDS - {"contradicts"} for ref in obj.get(field, [])}
    return refs | {obj[field] for field in SINGLE_REFERENCE_FIELDS if obj.get(field)}


def withheld_ids(objects: list[dict], audience: str) -> list[str]:
    """IDs the audience may see by label, but whose presence would hint at hidden records.

    A record is withheld when a hidden record refers to it and it has no
    relationship, in either direction, with any other visible record.
    """
    if audience not in LEVELS: raise ClaimRepoError(f"invalid audience {audience!r}")
    visible = {o["id"] for o in objects if LEVELS[o["visibility"]] <= LEVELS[audience]}
    linked, exposed = set(), set()
    for obj in objects:
        targets = (_references(obj) & visible) - {obj["id"]}
        if obj["id"] not in visible:
            exposed |= targets
        elif targets:
            linked |= targets | {obj["id"]}
    return sorted(exposed - linked)


def visible_graph(objects: list[dict], audience: str) -> list[dict]:
    withheld = set(withheld_ids(objects, audience))
    included = [o for o in objects if LEVELS[o["visibility"]] <= LEVELS[audience] and o["id"] not in withheld]
    ids = {o["id"] for o in included}
    result = []
    for obj in included:
        item = dict(obj)
        for field in REFERENCE_FIELDS:
            if field in item: item[field] = [ref for ref in item[field] if ref in ids]
        for field in SINGLE_REFERENCE_FIELDS:
            if field in item and item[field] not in ids: item.pop(field)
        if audience == "public":
            # Say whether a person or an agent wrote it, but not who.
            for field in AUTHOR_FIELDS:
                if field in item: item[field] = {"kind": item[field]["kind"]}
        result.append(item)
    return result


def standing(graph: list[dict]) -> dict[str, dict]:
    """Which records were replaced, and which still conflict, as far as this graph shows.

    A conflict counts for both sides, whichever one carries the flag, until a
    record that supersedes either side settles it.
    """
    ids = {obj["id"] for obj in graph}
    replaced, conflicts = {}, {}
    for obj in graph:
        for ref in obj.get("supersedes", []): replaced.setdefault(ref, set()).add(obj["id"])
    for obj in graph:
        for ref in obj.get("contradicts", []):
            if ref in ids and not {ref, obj["id"]} & set(replaced):
                conflicts.setdefault(ref, set()).add(obj["id"])
                conflicts.setdefault(obj["id"], set()).add(ref)
    result = {}
    for name, found in (("superseded_by", replaced), ("conflicts_with", conflicts)):
        for oid, others in found.items(): result.setdefault(oid, {})[name] = sorted(others)
    return result


def markdown_context(objects: list[dict], title: str, graph: list[dict] | None = None) -> str:
    notes = standing(objects if graph is None else graph)
    groups = {}
    for obj in objects: groups.setdefault(obj["type"], []).append(obj)
    lines = [f"# {title}", "", "Generated by claimrepo. Edit source records, not this file.", ""]
    for typ in sorted(groups):
        lines += [f"## {typ.replace('_', ' ').title()}", ""]
        for obj in groups[typ]:
            text = obj.get("summary") or obj.get("claim_text") or obj.get("decision") or obj.get("description") or str(obj.get("value", ""))
            note = "".join(f" [{name.replace('_', ' ')} {', '.join(f'`{ref}`' for ref in refs)}]" for name, refs in notes.get(obj["id"], {}).items())
            lines.append(f"- **{obj['title']}** (`{obj['id']}`): {text}".rstrip() + note)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build(root: Path, output: Path, audience: str = "private") -> dict:
    objects = validate_pack(root)
    graph = visible_graph(objects, audience)
    output.mkdir(parents=True, exist_ok=True)
    payload = {"format_version": 1, "audience": audience, "objects": graph}
    encoded = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    (output / "knowledge.json").write_text(encoded, encoding="utf-8")
    (output / "model-context.md").write_text(markdown_context(graph, f"Knowledge context ({audience})"), encoding="utf-8")
    return {"objects": len(graph), "withheld": withheld_ids(objects, audience), "sha256": hashlib.sha256(encoded.encode()).hexdigest()}
