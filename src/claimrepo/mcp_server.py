"""Small stdio MCP adapter for claimrepo knowledge packs."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import TextIO

from . import __version__
from .core import AUTHOR_FIELDS, LEVELS, ClaimRepoError, markdown_context, record_files, standing, validate_pack, visible_graph
from .writer import PackWriter

TEXT_FIELDS = (
    "title", "summary", "claim_text", "description", "decision", "rationale",
    "role", "kind", "status", "tags", "subject", "project", "source_ref", "related",
)


def _terms(value: str) -> set[str]:
    """Return deterministic word and character features for fuzzy retrieval."""
    words = re.findall(r"[a-z0-9]+", value.lower())
    features = {word for word in words if len(word) > 2}
    compact = " ".join(words)
    features.update(f"~{compact[i:i + 3]}" for i in range(max(0, len(compact) - 2)))
    return features


def _cosine(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / math.sqrt(len(left) * len(right))


def _label(value: object) -> str:
    """Keep self-reported names short and free of control characters."""
    return re.sub(r"[^A-Za-z0-9._:/@+ \[\]-]", "", value if isinstance(value, str) else "")[:100].strip()


class ClaimRepoMCP:
    def __init__(self, pack: Path, locations: Path | None = None, default_audience: str = "private", max_audience: str = "private", allowed_runners: tuple[str, ...] = (), allow_write: bool = False, allow_public_write: bool = False, agent_id: str | None = None, agent_model: str | None = None, allow_suggest: bool = False):
        self.pack = pack.resolve()
        self._load()
        self.default_audience = default_audience
        self.max_audience = max_audience
        if LEVELS[default_audience] > LEVELS[max_audience]:
            raise ClaimRepoError("default audience cannot exceed the server visibility ceiling")
        self.allowed_runners = set(allowed_runners)
        self.writer = PackWriter(self.pack, max_audience, allow_public_write) if allow_write or allow_public_write else None
        # Public records can be suggested on any server: nothing changes until a person accepts.
        self.suggester = PackWriter(self.pack, max_audience, allow_public=True, suggesting=True) if allow_suggest else None
        self.agent_id, self.agent_model = agent_id, agent_model
        self.harness: dict[str, str] = {}
        self.call_info: dict = {}
        self.locations = self._load_locations(locations)

    def _fingerprint(self) -> tuple:
        files = [self.pack / "claimrepo.yaml", *record_files(self.pack, ".yaml"), *record_files(self.pack, ".md")]
        return tuple((str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) for path in files for stat in [path.stat()])

    def _load(self) -> None:
        # Taken before reading, so a change made while reading is noticed next time.
        self.seen = self._fingerprint() if (self.pack / "claimrepo.yaml").is_file() else ()
        self.objects = validate_pack(self.pack)
        self.by_id = {obj["id"]: obj for obj in self.objects}

    def _refresh(self) -> None:
        """Pick up edits made by people, Git or other servers since the last call."""
        try:
            if self._fingerprint() != self.seen: self._load()
        except (ClaimRepoError, OSError, ValueError):
            # Someone may be halfway through an edit: keep answering from the last valid pack.
            # No details here, since they can name hidden records and clients may show this log.
            print("claimrepo: the pack has changed but is not valid, so the last valid version is in use; run claimrepo validate", file=sys.stderr)

    @staticmethod
    def _load_locations(path: Path | None) -> dict[str, str]:
        if not path or not path.exists():
            return {}
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise ClaimRepoError("locations must be a JSON object mapping stable IDs to paths")
        return data

    def _audience(self, arguments: dict) -> str:
        audience = arguments.get("audience", self.default_audience)
        if audience not in LEVELS:
            raise ClaimRepoError(f"invalid audience {audience!r}")
        if LEVELS[audience] > LEVELS[self.max_audience]:
            raise ClaimRepoError(f"audience {audience!r} exceeds this server's visibility ceiling")
        return audience

    def _visible(self, arguments: dict) -> list[dict]:
        return visible_graph(self.objects, self._audience(arguments))

    def _object(self, object_id: str, audience: str) -> dict:
        visible = {obj["id"]: obj for obj in visible_graph(self.objects, audience)}
        if object_id not in visible:
            raise ClaimRepoError(f"object {object_id!r} is unavailable at audience {audience!r}")
        return visible[object_id]

    def _with_standing(self, objects: list[dict], audience: str) -> list[dict]:
        """Say on both sides when a record was replaced or conflicts with another."""
        notes = standing(visible_graph(self.objects, audience))
        return [{**obj, **notes.get(obj["id"], {})} for obj in objects]

    @staticmethod
    def _text(obj: dict) -> str:
        return " ".join(str(obj.get(key, "")) for key in TEXT_FIELDS).lower()

    @staticmethod
    def _main_text(obj: dict) -> str:
        return obj.get("claim_text") or obj.get("summary") or obj.get("description") or obj.get("decision") or str(obj.get("value", ""))

    def search(self, query: str, audience: str, limit: int = 10, types: list[str] | None = None) -> list[dict]:
        words = {term for term in re.findall(r"[a-z0-9]+", query.lower()) if len(term) > 2}
        query_features = _terms(query)
        scored = []
        for obj in visible_graph(self.objects, audience):
            if types and obj["type"] not in types:
                continue
            text = self._text(obj)
            lexical = sum(3 if term in obj["title"].lower() else 1 for term in words if term in text)
            fuzzy = _cosine(query_features, _terms(text))
            score = lexical + fuzzy * 4
            if lexical or fuzzy >= 0.08:
                scored.append((score, obj))
        return [obj for _, obj in sorted(scored, key=lambda pair: (-pair[0], pair[1]["id"]))[:max(1, min(limit, 50))]]

    def grounded_context(self, query: str, audience: str, limit: int = 8) -> dict:
        matches = self.search(query, audience, limit)
        visible = {obj["id"]: obj for obj in visible_graph(self.objects, audience)}
        notes, items = standing(list(visible.values())), []
        for obj in matches:
            evidence = [visible[eid] for eid in obj.get("supported_by", []) if eid in visible]
            items.append({
                "id": obj["id"],
                "type": obj["type"],
                "title": obj["title"],
                "text": self._main_text(obj),
                "confidence": obj.get("confidence"),
                "epistemic_status": obj.get("epistemic_status"),
                "source_ref": obj.get("source_ref"),
                "source_locator": obj.get("source_locator"),
                "remote_url": obj.get("remote_url"),
                **{field: obj[field] for field in AUTHOR_FIELDS if field in obj},
                "supported_by": [
                    {"id": item["id"], "title": item["title"], "summary": item.get("summary", ""), "source_locator": item.get("source_locator"), "remote_url": item.get("remote_url")}
                    for item in evidence
                ],
                **{name: [{"id": ref, "title": visible[ref]["title"], "text": self._main_text(visible[ref])} for ref in refs] for name, refs in notes.get(obj["id"], {}).items()},
            })
        return {"query": query, "audience": audience, "items": items}

    def _resolve_locator(self, locator: str) -> Path:
        location_id, separator, relative = locator.partition(":")
        if not separator or location_id not in self.locations:
            raise ClaimRepoError("instruction source is not configured on this machine")
        root = Path(self.locations[location_id]).resolve()
        path = (root / relative).resolve()
        if path != root and root not in path.parents:
            raise ClaimRepoError("instruction locator escapes its configured store")
        if not path.is_file():
            raise ClaimRepoError("instruction source does not exist")
        return path

    def tool_definitions(self) -> list[dict]:
        audience = {"type": "string", "enum": list(LEVELS), "description": "Visibility ceiling; defaults to private."}
        definitions = [
            ("search_knowledge", "Search grounded claimrepo objects.", {"query": {"type": "string"}, "audience": audience, "types": {"type": "array", "items": {"type": "string"}}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, ["query"]),
            ("get_object", "Get one object with visibility-filtered relationships.", {"id": {"type": "string"}, "audience": audience}, ["id"]),
            ("list_objects", "List objects by type and optional status.", {"type": {"type": "string"}, "status": {"type": "string"}, "audience": audience, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
            ("get_context", "Build compact Markdown context for a question or task.", {"query": {"type": "string"}, "audience": audience, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}, ["query"]),
            ("get_grounded_context", "Return structured claims and visible supporting evidence for a question or task. If an item lists conflicts_with, report both sides instead of choosing one; if it lists superseded_by, use the newer record.", {"query": {"type": "string"}, "audience": audience, "limit": {"type": "integer", "minimum": 1, "maximum": 30}}, ["query"]),
            ("get_instructions", "Read the registered Markdown instructions for a visible tool, procedure, or skill.", {"id": {"type": "string"}, "audience": audience}, ["id"]),
            ("prepare_capability", "Return execution mode, risk, requirements, and instruction source without running anything.", {"id": {"type": "string"}, "audience": audience}, ["id"]),
        ]
        if self.allowed_runners:
            definitions.append(("run_capability", "Run an explicitly allowlisted read-only capability.", {"id": {"type": "string"}, "query": {"type": "string"}, "audience": audience}, ["id", "query"]))
        tools = [{"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}} for name, description, properties, required in definitions]
        return tools + (self._write_definitions() if self.writer else []) + ([self._suggest_definition()] if self.suggester else [])

    def _model_field(self) -> dict:
        return {} if self.agent_model else {"model": {"type": "string", "description": "The exact model ID you are running as, recorded with the change. Omit it if you are not sure."}}

    def _suggest_definition(self) -> dict:
        description = (
            "Suggest a change for a person to accept or reject. Nothing changes until they do, so do not tell the user it is done. Read the record first. "
            "To change a record, send id and changes (only the fields to change; null removes one; a list replaces the whole list). To add records, send them in add, evidence before the claim that cites it. "
            "Send both in one call when they belong together, such as new evidence and the claim it corrects. New records need id, type, title and epistemic_status; a claim also needs claim_text and confidence, and an observed claim needs supported_by. "
            "When two records disagree and you cannot tell which is right, set contradicts on one of them to list the other. "
            "You may suggest changes to public records, or making a record public. Give the reason in a sentence or two, with your source.")
        properties = {"reason": {"type": "string"}, "id": {"type": "string", "description": "The record to change."}, "changes": {"type": "object"}, "add": {"type": "array", "items": {"type": "object"}}, **self._model_field()}
        return {"name": "suggest_change", "description": description, "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
                "inputSchema": {"type": "object", "properties": properties, "required": ["reason"], "additionalProperties": False}}

    def _write_definitions(self) -> list[dict]:
        public = "Public records can be changed and published on this server." if self.writer.allow_public else "You cannot publish a record or change a public one; to correct a public claim, add a new claim that lists it under supersedes."
        add = (
            "Add one record to the pack. Search first so you do not duplicate one. Required fields: id (such as claim.topic.name), type, title, epistemic_status "
            "(observed: directly measured or documented; asserted: someone stated it; interpreted: your inference). A claim also needs claim_text and an honest confidence from 0 to 1. "
            "Add the evidence record first, then list its id under the claim's supported_by; an observed claim must have evidence. Record only what the user or a source supports. "
            "Dates and authorship are filled in for you. Visibility defaults to this server's ceiling. " + public)
        update = (
            "Change fields on one record. Read it first. Send only the fields to change; null removes an optional field. A list replaces the whole list. "
            "When new evidence changes a claim, update its text, confidence, epistemic_status and supported_by together. "
            "If two records disagree and you cannot tell which is right, set contradicts on one to list the other. You cannot change id or type, or make a record more visible. " + public)
        fields = {"type": "object", "description": "Record fields as in the pack format."}
        model = self._model_field()
        return [
            {"name": "add_record", "description": add, "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
             "inputSchema": {"type": "object", "properties": {"record": fields, **model}, "required": ["record"], "additionalProperties": False}},
            {"name": "update_record", "description": update, "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": False},
             "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "changes": fields, **model}, "required": ["id", "changes"], "additionalProperties": False}},
        ]

    def _author(self, reported_model: object) -> dict:
        """Who is writing. MCP names the harness but has no standard field for the
        model, so take the most reliable source: whoever runs the server, then the
        harness, then the agent's own word."""
        author = {"kind": "agent", "id": self.agent_id or self.harness.get("harness") or "unknown", **self.harness}
        for model, source in ((self.agent_model, "configured"), (self.call_info.get("model"), "harness"), (reported_model, "self_reported")):
            if _label(model):
                author.update(model=_label(model), model_source=source)
                break
        author["session"] = _label(self.call_info.get("session_id"))
        return {key: value for key, value in author.items() if value}

    def _write(self, name: str, arguments: dict) -> dict:
        author = self._author(arguments.get("model"))
        if name == "add_record":
            result = self.writer.add(arguments.get("record"), author)
        else:
            result = self.writer.update(str(arguments.get("id", "")), arguments.get("changes"), author)
        self._load()
        return {"saved": True, "record": result}

    def call_tool(self, name: str, arguments: dict) -> object:
        self._refresh()
        if self.writer and name in {"add_record", "update_record"}:
            return self._write(name, arguments)
        if self.suggester and name == "suggest_change":
            waiting = self.suggester.suggest(arguments.get("reason"), self._author(arguments.get("model")), arguments.get("add"), arguments.get("id"), arguments.get("changes"))
            return {"suggestion": waiting, "status": "waiting for a person to review; nothing has changed yet"}
        audience = self._audience(arguments)
        if name == "search_knowledge":
            return self._with_standing(self.search(str(arguments.get("query", "")), audience, int(arguments.get("limit", 10)), arguments.get("types")), audience)
        if name == "get_object":
            return self._with_standing([self._object(str(arguments.get("id", "")), audience)], audience)[0]
        if name == "list_objects":
            objects = self._visible(arguments)
            if arguments.get("type"): objects = [obj for obj in objects if obj["type"] == arguments["type"]]
            if arguments.get("status"): objects = [obj for obj in objects if obj.get("status") == arguments["status"]]
            return self._with_standing(objects[:max(1, min(int(arguments.get("limit", 100)), 200))], audience)
        if name == "get_context":
            matches = self.search(str(arguments.get("query", "")), audience, int(arguments.get("limit", 12)))
            return markdown_context(matches, f"Knowledge context for: {arguments['query']}", self._visible(arguments))
        if name == "get_grounded_context":
            return self.grounded_context(str(arguments.get("query", "")), audience, int(arguments.get("limit", 8)))
        if name in {"get_instructions", "prepare_capability", "run_capability"}:
            obj = self._object(str(arguments.get("id", "")), audience)
            if obj["type"] not in {"tool", "procedure", "skill"}:
                raise ClaimRepoError("object is not a capability")
            if name == "prepare_capability":
                fields = ("id", "title", "summary", "execution_mode", "runner", "risk_level", "requires_confirmation", "platforms", "input_hints", "instructions_locator", "related")
                return {field: obj[field] for field in fields if field in obj}
            if name == "get_instructions":
                locator = obj.get("instructions_locator")
                if not locator: raise ClaimRepoError("capability has no registered instruction source")
                content = self._resolve_locator(locator).read_text()
                return {"id": obj["id"], "locator": locator, "content": content[:100_000], "truncated": len(content) > 100_000}
            runner = obj.get("runner")
            if runner not in self.allowed_runners or obj.get("risk_level") != "read_only" or obj.get("requires_confirmation", True):
                raise ClaimRepoError("capability is not allowlisted for unattended read-only execution")
            if runner != "mdfind":
                raise ClaimRepoError(f"runner {runner!r} has no installed adapter")
            query = str(arguments.get("query", "")).strip()
            if not query or len(query) > 200: raise ClaimRepoError("query must contain 1–200 characters")
            result = subprocess.run(["mdfind", query], capture_output=True, text=True, timeout=15, check=False)
            paths = [line for line in result.stdout.splitlines() if line][:100]
            return {"results": paths, "count": len(paths), "truncated": len(paths) == 100}
        raise ClaimRepoError(f"unknown tool {name!r}")

    def resources(self) -> list[dict]:
        return [
            {"uri": f"claimrepo://context/{audience}", "name": f"Knowledge context ({audience})", "description": f"Visibility-filtered claimrepo context at the {audience} ceiling.", "mimeType": "text/markdown"}
            for audience in LEVELS if LEVELS[audience] <= LEVELS[self.max_audience]
        ]

    def read_resource(self, uri: str) -> dict:
        self._refresh()
        prefix = "claimrepo://context/"
        if not uri.startswith(prefix) or uri[len(prefix):] not in LEVELS:
            raise ClaimRepoError(f"unknown resource {uri!r}")
        audience = uri[len(prefix):]
        if LEVELS[audience] > LEVELS[self.max_audience]:
            raise ClaimRepoError(f"resource exceeds this server's visibility ceiling")
        return {"uri": uri, "mimeType": "text/markdown", "text": markdown_context(visible_graph(self.objects, audience), f"Knowledge context ({audience})")}

    def handle(self, request: dict) -> dict | None:
        method, request_id = request.get("method"), request.get("id")
        if request_id is None:
            return None
        try:
            if method == "initialize":
                client = request.get("params", {}).get("clientInfo", {})
                self.harness = {"harness": _label(client.get("name")), "harness_version": _label(client.get("version"))}
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}, "resources": {}}, "serverInfo": {"name": "claimrepo", "version": __version__}}
            elif method == "ping": result = {}
            elif method == "tools/list": result = {"tools": self.tool_definitions()}
            elif method == "tools/call":
                params = request.get("params", {})
                # Codex describes each call here; other harnesses may send nothing.
                info = (params.get("_meta") or {}).get("x-codex-turn-metadata")
                self.call_info = info if isinstance(info, dict) else {}
                payload = self.call_tool(params.get("name", ""), params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": payload if isinstance(payload, str) else json.dumps(payload, indent=2)}], "isError": False}
            elif method == "resources/list": result = {"resources": self.resources()}
            elif method == "resources/read": result = {"contents": [self.read_resource(request.get("params", {}).get("uri", ""))]}
            elif method == "prompts/list": result = {"prompts": []}
            else: return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"method not found: {method}"}}
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except (ClaimRepoError, ValueError, TypeError) as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": str(exc)}}
        except OSError as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": f"file error: {exc.strerror}"}}

    def serve(self, source: TextIO = sys.stdin, sink: TextIO = sys.stdout) -> None:
        for line in source:
            try:
                request = json.loads(line)
                response = self.handle(request)
            except json.JSONDecodeError as exc:
                response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            if response is not None:
                sink.write(json.dumps(response, separators=(",", ":")) + "\n")
                sink.flush()
