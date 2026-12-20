"""Suggestions: changes an agent proposes and a person accepts or rejects.

Each one is a Markdown file in suggestions/, outside the records, so nothing an
agent suggests is served as a fact. The text below the fields is the reason.
"""
from __future__ import annotations

from pathlib import Path

from .core import LEVELS, ClaimRepoError, _check, object_schema
from .markdown import MarkdownError, _field, _format, _split, read_fields

SUGGESTIONS = "suggestions"


def _schema() -> dict:
    record = object_schema()
    text = {"type": "string", "minLength": 1}
    return {"type": "object", "additionalProperties": False, "required": ["suggested", "by", "clearance", "reason"], "properties": {
        "suggested": {"type": "string", "format": "date"},
        "by": record["properties"]["created_by"],
        "clearance": {"type": "string", "enum": list(LEVELS)},
        "record": text, "based_on": text,
        "changes": {"type": "object", "properties": record["properties"]},
        "add": {"type": "array", "items": {"type": "object"}},
        "reason": text,
    }}


def suggestion_files(root: Path) -> list[Path]:
    return sorted(path for path in (root / SUGGESTIONS).glob("*.md") if path.name.lower() != "readme.md")


def find_suggestion(root: Path, suggestion_id: str) -> Path:
    # Matched against the folder's own listing, so the id can never be a path elsewhere.
    for path in suggestion_files(root):
        if path.stem == suggestion_id: return path
    raise ClaimRepoError(f"no suggestion {suggestion_id!r} is waiting")


def _parse(text: str) -> dict:
    schema = _schema()
    head, body = _split(text)
    item = read_fields("\n".join(head), schema)
    if body.strip(): item["reason"] = body.strip()
    # null in changes means "remove this field", so only the resulting record can be checked.
    errors = _check(item, {**schema, "properties": {**schema["properties"], "changes": {"type": "object"}}}, "suggestion")
    if errors: raise MarkdownError("; ".join(errors))
    return item


def read_suggestion(path: Path) -> dict:
    try: return _parse(path.read_text(encoding="utf-8"))
    except (MarkdownError, UnicodeDecodeError) as exc: raise ClaimRepoError(f"{SUGGESTIONS}/{path.name}: {exc}") from exc


def write_suggestion(item: dict) -> str:
    lines = [line for key in ("suggested", "by", "clearance", "record", "based_on") if key in item for line in _field(key, item[key])]
    if "changes" in item: lines += ["changes:", *(f"  {key}: {_format(value)}" for key, value in item["changes"].items())]
    if "add" in item: lines += ["add:", *(f"  - {_format(record)}" for record in item["add"])]
    text = "\n".join(["---", *lines, "---", "", item["reason"]]) + "\n"
    try: same = _parse(text) == item
    except MarkdownError: same = False
    if not same: raise ClaimRepoError("this suggestion cannot be written as Markdown")
    return text


def waiting(root: Path, objects: list[dict]) -> list[dict]:
    """Every suggestion, with each changed field as it is now and as it would become."""
    by_id, result = {obj["id"]: obj for obj in objects}, []
    for path in suggestion_files(root):
        item = read_suggestion(path)
        now = by_id.get(item.get("record"), {})
        after = {**now, **item.get("changes", {})}
        new = item.get("add", [])
        publishes = [record.get("id") for record in new if record.get("visibility") == "public"]
        if item.get("record") and after.get("visibility") == "public": publishes.append(item["record"])
        result.append({**item, "id": path.stem, "add": new, "public": publishes,
                       "changes": [{"field": key, "now": now.get(key), "new": value} for key, value in item.get("changes", {}).items()]})
    return result
