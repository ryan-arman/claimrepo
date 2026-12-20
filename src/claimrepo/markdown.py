"""One record per Markdown file: fields at the top, the main text as the body.

    ---
    id: claim.example
    type: claim
    supported_by:
      - evidence.example
    ---

    The claim itself.

The fields use a small, strict part of YAML, so the engine needs no YAML library.
Anything outside that part is an error rather than a guess.
"""
from __future__ import annotations

import json
import re

# The field each record type keeps in the body. Every other type uses summary.
BODY_FIELDS = {"claim": "claim_text", "decision": "decision", "preference": "value"}
LAST = ("created", "updated", "created_by", "edited_by", "reviewed_by")
_KEY = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*):(?:[ ]+(.*))?$")
_NUMBER = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PLAIN = re.compile(r"[A-Za-z](?:[\w .,;/()'+=&@%*\[\]!?–—’-]|:(?=\S)|#(?<! #))*")
_WORDS = {"true", "false", "null", "yes", "no", "on", "off", "y", "n"}


class MarkdownError(ValueError):
    pass


class _Plain(str):
    """An unquoted value. Whether 2026 is text or a number depends on the field."""


def body_field(record: dict) -> str:
    return BODY_FIELDS.get(str(record.get("type")), "summary")


# Reading

def _split(text: str) -> tuple[list[str], str]:
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        raise MarkdownError("not a record: it has to start with --- and its fields. Keep other notes outside knowledge/ and work/")
    for number, line in enumerate(lines[1:], 1):
        if line.rstrip() == "---": return lines[1:number], "\n".join(lines[number + 1:])
    raise MarkdownError("the fields have to end with a line containing only ---")


def _blank(line: str) -> bool:
    return not line.strip() or line.lstrip().startswith("#")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _scalar(text: str, where: str):
    text = text.strip()
    if text[:1] in ('"', "{", "["):
        try:
            value, end = json.JSONDecoder().raw_decode(text)
            rest = text[end:].strip()
            if not rest or rest.startswith("#"): return value
        except json.JSONDecodeError:
            link = re.fullmatch(r"\[\[[^\[\]]+\]\]", text)
            if link: return text
            if text[0] == "[" and text[-1] == "]" and not re.search(r"[\[\]{}\"':#]", text[1:-1]):
                return [_Plain(item.strip()) for item in text[1:-1].split(",") if item.strip()]
        raise MarkdownError(f"{where}: cannot read {text[:60]!r}; write it as JSON on one line")
    if text[:1] == "'":
        quoted = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", text)
        if not quoted: raise MarkdownError(f"{where}: the quote is not closed on the same line")
        return quoted[1].replace("''", "'")
    text = re.split(r"(?:^|\s)#", text, maxsplit=1)[0].strip()
    if text[:1] and text[0] in "&*!|>%@`,]}" or re.match(r"[-?:](\s|$)", text): raise MarkdownError(f"{where}: put quotes around {text[:60]!r}")
    if re.search(r":(\s|$)", text): raise MarkdownError(f"{where}: put quotes around text that contains a colon and a space")
    return _Plain(text)


def _block(lines: list[str], where: str):
    """A list or mapping indented under its field."""
    lines = [line for line in lines if not _blank(line)]
    if any("\t" in line[:len(line) - len(line.lstrip())] for line in lines): raise MarkdownError(f"{where}: indent with spaces, not tabs")
    depth = _indent(lines[0])
    if lines[0].lstrip().startswith("- "):
        for line in lines:
            if _indent(line) != depth or not line.lstrip().startswith("- "): raise MarkdownError(f"{where}: each list item has to fit on one line")
        return [_scalar(line.lstrip()[2:], where) for line in lines]
    return {key: value for key, value, _, _ in _fields([line[depth:] if _indent(line) >= depth else line.lstrip() + "\0" for line in lines], where + ".")}


def _literal(lines: list[str], keep: bool) -> str:
    depth = min((_indent(line) for line in lines if line.strip()), default=0)
    return "\n".join(line[depth:] for line in lines).rstrip("\n") + ("\n" if keep else "")


def _fields(lines: list[str], where: str = "") -> list[tuple[str, object, int, int]]:
    """(key, value, first line, line after the last) for each field."""
    found, seen, i = [], set(), 0
    while i < len(lines):
        if _blank(lines[i]):
            i += 1
            continue
        match = _KEY.match(lines[i].rstrip())
        if not match: raise MarkdownError(f"{where or 'fields'}: cannot read the line {lines[i].strip()[:60]!r}")
        key, rest, start = match[1], (match[2] or "").strip(), i
        if key in seen: raise MarkdownError(f"{where}{key}: appears twice")
        seen.add(key)
        i += 1
        # A list may also sit at the same indentation as its field.
        while i < len(lines) and (not lines[i].strip() or lines[i].startswith((" ", "\t")) or (not rest and lines[i].startswith("- "))): i += 1
        while i > start + 1 and _blank(lines[i - 1]): i -= 1
        nested = [line for line in lines[start + 1:i] if not _blank(line)]
        if rest in ("|", "|-"): value = _literal(lines[start + 1:i], rest == "|")
        elif nested and rest and not rest.startswith("#"): raise MarkdownError(f"{where}{key}: the value has to fit on one line; use quotes with \\n, or |")
        elif nested: value = _block(nested, where + key)
        else: value = _scalar(rest, where + key)
        found.append((key, value, start, i))
    return found


def _resolve(value, schema: dict):
    if isinstance(value, _Plain):
        text = str(value)
        if text in ("", "~", "null"): return None
        if schema.get("type") == "string": return text
        if text in ("true", "false"): return text == "true"
        return json.loads(text) if _NUMBER.fullmatch(text) else text
    if isinstance(value, list): return [_resolve(item, schema.get("items", {})) for item in value]
    if isinstance(value, dict): return {key: _resolve(item, schema.get("properties", {}).get(key, {})) for key, item in value.items()}
    return value


def read_fields(text: str, schema: dict) -> dict:
    values = ((key, _resolve(value, schema.get("properties", {}).get(key, {}))) for key, value, _, _ in _fields(text.replace("\r\n", "\n").split("\n")))
    # A field left empty, as note-taking apps do, is the same as no field.
    return {key: value for key, value in values if value is not None}


def read_record(text: str, schema: dict, links: set[str]) -> dict:
    head, body = _split(text)
    record = read_fields("\n".join(head), schema)
    for field in links & set(record):
        value = record[field]
        record[field] = [_unlink(item) for item in value] if isinstance(value, list) else _unlink(value)
    body, field = body.strip("\n"), body_field(record)
    if body.strip():
        if field in record: raise MarkdownError(f"{field} is both a field and the text below the fields; keep one")
        record[field] = body
    return record


def _unlink(value):
    """Accept [[claim.example]] and [[claim.example|label]], the way note apps write links."""
    match = re.fullmatch(r"\[\[([^\[\]|#]+)(?:\|[^\[\]]*)?\]\]", value.strip()) if isinstance(value, str) else None
    return match[1].strip() if match else value


# Writing

def _format(value) -> str:
    if isinstance(value, str) and (_DATE.fullmatch(value) or (_PLAIN.fullmatch(value) and value == value.strip() and value.lower() not in _WORDS and " #" not in value)): return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _field(key: str, value) -> list[str]:
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        return [f"{key}:", *(f"  - {_format(item)}" for item in value)]
    return [f"{key}: {_format(value)}"]


def _fits_body(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\r" not in value and value == value.strip("\n")


def write_record(record: dict, order: list[str]) -> str:
    field = body_field(record)
    body = record[field] if _fits_body(record.get(field)) else None
    keys = [key for key in (*(k for k in order if k not in LAST), *LAST) if key in record and not (key == field and body is not None)]
    lines = [line for key in keys for line in _field(key, record[key])]
    return "\n".join(["---", *lines, "---", *(["", body] if body is not None else [])]) + "\n"


def edit_record(text: str, before: dict, after: dict) -> str:
    """Change only the fields that differ, leaving every other line as it was."""
    newline = "\r\n" if "\r\n" in text else "\n"
    head, body = _split(text)
    spans = {key: (start, end) for key, _, start, end in _fields(head)}
    field = body_field(after)
    changed = [key for key in {**before, **after} if before.get(key) != after.get(key) or (key in before) != (key in after)]
    if field in changed and field not in spans and (field not in after or _fits_body(after[field])):
        body = "\n" + after[field] + "\n" if field in after else ""
        changed.remove(field)
    elif field in changed: body = body if field in spans else ""
    lines: list[str] = []
    at = 0
    for key, (start, end) in sorted(spans.items(), key=lambda item: item[1]):
        lines += head[at:start]
        if key not in changed: lines += head[start:end]
        elif key in after: lines += _field(key, after[key])
        at = end
    lines += head[at:]
    for key in changed:
        if key in after and key not in spans: lines += _field(key, after[key])
    return newline.join("\n".join(["---", *lines, "---", body]).split("\n"))
