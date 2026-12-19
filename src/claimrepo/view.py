"""A read-only page for looking through a pack: one HTML file that loads nothing else."""
from __future__ import annotations

import json
from pathlib import Path

from .core import read_manifest, validate_pack, visible_graph


def render(root: Path, audience: str) -> str:
    records = visible_graph(validate_pack(root), audience)
    data = {"title": read_manifest(root).get("title") or root.resolve().name, "audience": audience, "records": records}
    # Record text is untrusted: it must not be able to close the script element.
    encoded = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    template = (Path(__file__).resolve().parent / "view.html").read_text(encoding="utf-8")
    return template.replace("/*DATA*/null", encoded)
