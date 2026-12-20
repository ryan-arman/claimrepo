"""A read-only page for looking through a pack: one HTML file that loads nothing else."""
from __future__ import annotations

import json
from pathlib import Path

from .core import LEVELS, REFERENCE_FIELDS, read_manifest, standing, validate_pack, visible_graph
from .suggestions import waiting


def _suggestions(root: Path, objects: list[dict], records: list[dict], audience: str) -> list[dict]:
    """Suggestions this audience may read. None on a public page: nobody has approved them."""
    if audience == "public": return []
    result, visible = [], {record["id"] for record in records}
    for item in waiting(root, objects):
        # The reason and new text may repeat anything the agent could read.
        if LEVELS[item["clearance"]] > LEVELS[audience] or (item.get("record") and item["record"] not in visible): continue
        if any(record.get("visibility") not in LEVELS or LEVELS[record["visibility"]] > LEVELS[audience] for record in item["add"]): continue
        known = visible | {record.get("id") for record in item["add"]}
        changes = [{**change, **{side: [ref for ref in change[side] or [] if ref in known] for side in ("now", "new")}} if change["field"] in REFERENCE_FIELDS else change for change in item["changes"]]
        result.append({**item, "changes": changes})
    return result


def render(root: Path, audience: str) -> str:
    objects = validate_pack(root)
    records = visible_graph(objects, audience)
    data = {"title": read_manifest(root).get("title") or root.resolve().name, "audience": audience, "records": records, "suggestions": _suggestions(root, objects, records, audience), "notes": standing(records)}
    # Record text is untrusted: it must not be able to close the script element.
    encoded = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    template = (Path(__file__).resolve().parent / "view.html").read_text(encoding="utf-8")
    return template.replace("/*DATA*/null", encoded)
