import contextlib
import io
import json
import shutil
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path

from claimrepo.cli import main
from claimrepo.core import ClaimRepoError, build, validate_pack
from claimrepo.mcp_server import ClaimRepoMCP

ROOT = Path(__file__).resolve().parents[1]
TODAY = date.today().isoformat()
EVIDENCE = {"id": "evidence.lux-test", "type": "evidence", "title": "Lux test", "summary": "Measured six rivals.", "visibility": "private", "epistemic_status": "observed"}
CLAIM = {"id": "claim.glowpost.beam", "type": "claim", "title": "Beam", "claim_text": "Lights 80 metres of road.", "confidence": 0.8, "visibility": "private", "epistemic_status": "asserted", "subject": "project.glowpost"}


class PackCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack = Path(tmp.name) / "pack"
        shutil.copytree(ROOT / "tests/fixtures/product-v1", self.pack)

    def server(self, audience="private", **options):
        return ClaimRepoMCP(self.pack, None, audience, audience, **{"allow_write": True, **options})

    def add(self, record, **options): return self.server(**options).call_tool("add_record", {"record": record})
    def update(self, oid, changes, **options): return self.server(**options).call_tool("update_record", {"id": oid, "changes": changes})
    def files(self): return {str(p.relative_to(self.pack)): p.read_bytes() for p in self.pack.rglob("*") if p.is_file()}

    def refused(self, pattern, call):
        before = self.files()
        with self.assertRaisesRegex(ClaimRepoError, pattern): call()
        self.assertEqual(self.files(), before)


class WriterTests(PackCase):
    def test_writing_is_off_by_default(self):
        server = self.server(allow_write=False)
        self.assertFalse({"add_record", "update_record"} & {t["name"] for t in server.tool_definitions()})
        self.refused("unknown tool", lambda: server.call_tool("add_record", {"record": CLAIM}))

    def test_public_server_needs_explicit_public_write(self):
        with self.assertRaisesRegex(ClaimRepoError, "not public by default"): self.server("public")
        self.server("public", allow_public_write=True)

    def test_add_is_saved_stamped_and_readable_at_once(self):
        server = self.server()
        server.handle({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "test-bot\n", "version": "2.1"}}})
        server.call_tool("add_record", {"record": EVIDENCE})
        result = server.call_tool("add_record", {"record": {**CLAIM, "supported_by": ["evidence.lux-test"]}, "model": "model-x"})
        self.assertEqual(result["record"]["created"], TODAY)
        self.assertEqual(result["record"]["created_by"], {"kind": "agent", "id": "test-bot", "harness": "test-bot", "harness_version": "2.1", "model": "model-x", "model_source": "self_reported"})
        self.assertEqual(server.call_tool("get_object", {"id": CLAIM["id"]})["claim_text"], CLAIM["claim_text"])
        self.assertTrue((self.pack / "knowledge/added/claim.glowpost.beam.yaml").is_file())
        self.assertEqual(len(validate_pack(self.pack)), 18)

    def test_new_records_default_to_the_servers_ceiling(self):
        record = {k: v for k, v in CLAIM.items() if k != "visibility"}
        self.assertEqual(self.add(record, audience="confidential")["record"]["visibility"], "confidential")

    def test_update_changes_only_one_record_in_the_file(self):
        path = self.pack / "knowledge/claims.yaml"
        before = path.read_text().splitlines()
        self.update("claim.glowpost.brightest", {"confidence": 0.2, "claim_text": "Not the brightest — a rival is.", "review_on": None})
        after = path.read_text().splitlines()
        self.assertEqual(len(before), len(after))
        self.assertEqual(sum(a != b for a, b in zip(before, after)), 1)
        record = next(o for o in validate_pack(self.pack) if o["id"] == "claim.glowpost.brightest")
        self.assertEqual((record["confidence"], record["updated"], record["created"]), (0.2, TODAY, "2026-02-02"))
        self.assertNotIn("review_on", record)
        self.assertIn("—", path.read_text(encoding="utf-8"))

    def test_update_handles_single_record_files(self):
        self.add(CLAIM)
        self.update(CLAIM["id"], {"confidence": 0.5})
        self.assertEqual(json.loads((self.pack / "knowledge/added/claim.glowpost.beam.yaml").read_text())["confidence"], 0.5)

    def test_public_records_are_protected(self):
        self.refused("public", lambda: self.update("claim.glowpost.rain", {"claim_text": "Fine underwater."}))
        self.refused("cannot publish", lambda: self.add({**CLAIM, "visibility": "public"}))
        self.refused("exceeds", lambda: self.add({**CLAIM, "visibility": "confidential"}))
        self.update("claim.glowpost.rain", {"confidence": 0.8}, allow_public_write=True)

    def test_records_cannot_be_made_more_visible(self):
        self.refused("cannot publish", lambda: self.update("claim.glowpost.brightest", {"visibility": "public"}))
        self.refused("more visible", lambda: self.update("claim.glowpost.brightest", {"visibility": "public"}, allow_public_write=True))
        self.refused("more visible", lambda: self.update("constraint.glowpost.unit-cost", {"visibility": "private"}, audience="confidential"))

    def test_hidden_records_cannot_be_changed_or_linked(self):
        for oid in ("opportunity.tessamark.retail", "org.tessamark", "claim.no-such"):
            self.refused("unavailable", lambda: self.update(oid, {"title": "x"}))
            self.refused("unavailable", lambda: self.add({**CLAIM, "related": [oid]}))

    def test_links_the_caller_cannot_see_are_kept(self):
        path = self.pack / "knowledge/claims.yaml"
        path.write_text(path.read_text().replace('["evidence.forum-post"]', '["evidence.forum-post", "opportunity.tessamark.retail"]'))
        result = self.update("claim.glowpost.brightest", {"supported_by": ["evidence.battery-test"]})
        self.assertEqual(result["record"]["supported_by"], ["evidence.battery-test"])
        record = next(o for o in validate_pack(self.pack) if o["id"] == "claim.glowpost.brightest")
        self.assertEqual(record["supported_by"], ["evidence.battery-test", "opportunity.tessamark.retail"])

    def test_claims_need_confidence_and_observed_claims_need_evidence(self):
        self.refused("needs confidence", lambda: self.add({k: v for k, v in CLAIM.items() if k != "confidence"}))
        self.refused("needs supported_by", lambda: self.add({**CLAIM, "epistemic_status": "observed"}))
        self.refused("needs supported_by", lambda: self.update("claim.glowpost.brightest", {"epistemic_status": "observed", "supported_by": []}))

    def test_bad_records_are_not_saved(self):
        for change in ({"id": "claim.../../escape"}, {"id": "claim.x\n"}, {"id": "claim.glowpost.rain"}, {"id": None}, {"mystery": 1}, {"confidence": 2}, {"confidence": True}):
            self.refused("", lambda: self.add({**CLAIM, **change}))
        before = self.files()
        with self.assertRaises((ClaimRepoError, ValueError)): self.add({**CLAIM, "confidence": float("nan")})
        self.assertEqual(self.files(), before)

    def test_refusals_say_what_is_allowed(self):
        self.refused("use one of proposed, ready", lambda: self.update("task.verify-brightness", {"status": "done"}))

    def test_agents_cannot_touch_capabilities_history_or_authorship(self):
        self.refused("tools, procedures", lambda: self.add({**CLAIM, "type": "tool"}))
        for field, value in (("runner", "mdfind"), ("instructions_locator", "x:y"), ("created_by", {"kind": "human", "name": "someone"}), ("edited_by", {"kind": "human", "name": "someone"}), ("created", "2020-01-01")):
            self.refused("cannot be set", lambda: self.add({**CLAIM, field: value}))
        self.refused("cannot be set", lambda: self.update("claim.glowpost.brightest", {"id": "claim.other"}))
        self.refused("history", lambda: self.update("status.event.tessamark.negotiating", {"to_status": "won"}, audience="confidential"))

    def test_symlinks_cannot_lead_writes_outside_the_pack(self):
        outside = self.pack.parent / "outside"
        outside.mkdir()
        (self.pack / "knowledge/added").symlink_to(outside)
        with self.assertRaisesRegex(ClaimRepoError, "inside the pack"): self.add(CLAIM)
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_broken_pack_is_reported_without_details(self):
        server = self.server()
        path = self.pack / "knowledge/partnerships.yaml"
        path.write_text(path.read_text().replace('"project.glowpost"', '"project.missing"'))
        with self.assertRaises(ClaimRepoError) as caught: server.call_tool("add_record", {"record": CLAIM})
        self.assertNotIn("tessamark", str(caught.exception))

    def test_a_running_server_picks_up_edits_made_elsewhere(self):
        server = self.server(allow_write=False)
        path = self.pack / "knowledge/claims.yaml"
        original = path.read_text()
        battery = lambda: server.call_tool("get_object", {"id": "claim.glowpost.battery-life"})["claim_text"]
        self.assertIn("40 hours", battery())
        path.write_text(original.replace("40 hours", "38 hours"))
        self.assertIn("38 hours", battery())
        self.assertIn("38 hours", server.read_resource(server.resources()[0]["uri"])["text"])
        path.write_text(original[:-20])  # half-finished edit
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors): self.assertIn("38 hours", battery())
        self.assertIn("last valid version", errors.getvalue())
        path.write_text(original.replace('"visibility": "public"', '"visibility": "confidential"'))
        with self.assertRaisesRegex(ClaimRepoError, "unavailable"): battery()
        path.write_text(original)
        (self.pack / "knowledge/new.yaml").write_text(json.dumps({**CLAIM, "created": TODAY, "updated": TODAY}))
        self.assertEqual(server.call_tool("get_object", {"id": CLAIM["id"]})["title"], "Beam")
        (self.pack / "knowledge/new.yaml").unlink()
        with self.assertRaisesRegex(ClaimRepoError, "unavailable"): server.call_tool("get_object", {"id": CLAIM["id"]})

    def test_edits_by_others_survive_and_parallel_writers_do_not_clash(self):
        server = self.server()
        path = self.pack / "knowledge/claims.yaml"
        path.write_text(path.read_text().replace("40 hours", "41 hours"))
        servers = [self.server() for _ in range(8)]
        errors = []
        def work(i):
            try:
                servers[i].call_tool("add_record", {"record": {**CLAIM, "id": f"claim.parallel-{i}"}})
                servers[i].call_tool("update_record", {"id": "claim.glowpost.brightest", "changes": {"tags": [f"t{i}"]}})
            except Exception as exc: errors.append(exc)
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        server.call_tool("update_record", {"id": "claim.glowpost.brightest", "changes": {"confidence": 0.3}})
        self.assertEqual(errors, [])
        self.assertIn("41 hours", path.read_text())
        self.assertEqual(len(validate_pack(self.pack)), 24)


class AuthorTests(PackCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): main([args[0], str(self.pack), *args[1:]])
        return json.loads(out.getvalue())

    def test_edits_keep_the_creator_and_name_the_editor(self):
        self.cli("add", json.dumps(CLAIM), "--author", "Sam Example", "--author-id", "sam")
        server = self.server(agent_id="research-agent", agent_model="model-y")
        server.handle({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "harness-z"}}})
        record = server.call_tool("update_record", {"id": CLAIM["id"], "changes": {"confidence": 0.6}, "model": "something else"})["record"]
        self.assertEqual(record["created_by"], {"kind": "human", "name": "Sam Example", "id": "sam"})
        self.assertEqual(record["edited_by"], {"kind": "agent", "id": "research-agent", "harness": "harness-z", "model": "model-y", "model_source": "configured"})
        self.assertNotIn("model", server.tool_definitions()[-1]["inputSchema"]["properties"])

    def test_model_and_session_come_from_the_harness_when_it_sends_them(self):
        server = self.server()
        server.handle({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "codex-mcp-client"}}})
        call = {"id": 2, "method": "tools/call", "params": {"name": "add_record", "arguments": {"record": CLAIM, "model": "guess"},
                "_meta": {"x-codex-turn-metadata": {"model": "model-h", "session_id": "s-1"}}}}
        author = json.loads(server.handle(call)["result"]["content"][0]["text"])["record"]["created_by"]
        self.assertEqual((author["model"], author["model_source"], author["session"]), ("model-h", "harness", "s-1"))

    def test_agent_without_any_details_is_still_marked(self):
        self.assertEqual(self.add(CLAIM)["record"]["created_by"], {"kind": "agent", "id": "unknown"})

    def test_public_views_show_the_kind_of_author_only(self):
        self.cli("update", "claim.glowpost.rain", '{"confidence": 0.85}', "--author", "Sam Example", "--author-email", "sam@example.com")
        public = ClaimRepoMCP(self.pack, None, "public", "public")
        self.assertEqual(public.call_tool("get_object", {"id": "claim.glowpost.rain"})["edited_by"], {"kind": "human"})
        build(self.pack, self.pack.parent / "out", "public")
        self.assertNotIn("sam", (self.pack.parent / "out/knowledge.json").read_text().lower())
        self.assertIn("Sam Example", json.dumps(self.server().call_tool("get_object", {"id": "claim.glowpost.rain"})))

    def test_people_can_publish_but_still_cannot_forge_authorship(self):
        self.assertEqual(self.cli("update", "claim.glowpost.brightest", '{"visibility": "public"}', "--author", "Sam")["visibility"], "public")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cli("update", "claim.glowpost.rain", '{"edited_by": {"kind": "agent", "id": "x"}}', "--author", "Sam")

    def test_authors_need_an_identity(self):
        path = self.pack / "knowledge/added/x.yaml"
        path.parent.mkdir()
        for author in ({"kind": "human"}, {"kind": "agent", "name": "x"}, {"kind": "robot", "id": "x"}, "Sam"):
            path.write_text(json.dumps({**CLAIM, "created": TODAY, "updated": TODAY, "created_by": author}))
            with self.assertRaises(ClaimRepoError): validate_pack(self.pack)


if __name__ == "__main__": unittest.main()
