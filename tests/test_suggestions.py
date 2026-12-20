import contextlib
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from claimrepo.cli import main
from claimrepo.core import ClaimRepoError, build, markdown_context, validate_pack, visible_graph
from claimrepo.mcp_server import ClaimRepoMCP
from claimrepo.view import render

ROOT = Path(__file__).resolve().parents[1]
BRIGHT, RAIN = "claim.glowpost.brightest", "claim.glowpost.rain"
LAB = {"id": "evidence.lab", "type": "evidence", "title": "Lab report", "summary": "Second of seven.", "epistemic_status": "observed"}
SECOND = {"claim_text": "Second brightest of seven.", "confidence": 0.95, "epistemic_status": "observed", "supported_by": ["evidence.lab"]}


class Case(unittest.TestCase):
    source = "examples/product"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack = Path(tmp.name) / "pack"
        shutil.copytree(ROOT / self.source, self.pack, ignore=shutil.ignore_patterns("suggestions"))

    def server(self, audience="private", **options): return ClaimRepoMCP(self.pack, None, audience, audience, **{"allow_suggest": True, "agent_id": "bot", **options})
    def suggest(self, audience="private", **arguments): return self.server(audience).call_tool("suggest_change", {"reason": "The lab measured it.", **arguments})["suggestion"]
    def files(self): return {str(p.relative_to(self.pack)): p.read_bytes() for p in self.pack.rglob("*") if p.is_file()}
    def record(self, oid): return next(o for o in validate_pack(self.pack) if o["id"] == oid)

    def cli(self, *args, answers=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin.isatty", return_value=answers is not None, create=True), mock.patch("builtins.input", side_effect=answers or []):
            try: main([args[0], str(self.pack), *args[1:]])
            except SystemExit: pass
        return out.getvalue() + err.getvalue()

    def refused(self, pattern, call):
        before = self.files()
        with self.assertRaisesRegex(ClaimRepoError, pattern): call()
        self.assertEqual(self.files(), before)


class SuggestionTests(Case):
    def test_off_by_default_and_separate_from_writing(self):
        names = lambda **o: {t["name"] for t in self.server(**o).tool_definitions()}
        self.assertNotIn("suggest_change", names(allow_suggest=False, allow_write=True))
        self.assertFalse({"add_record", "update_record"} & names())

    def test_nothing_changes_until_a_person_accepts(self):
        before, records = self.files(), validate_pack(self.pack)
        sid = self.suggest(id=BRIGHT, changes=SECOND, add=[LAB])
        self.assertEqual({k: v for k, v in self.files().items() if not k.startswith("suggestions/")}, before)
        self.assertNotIn("Second brightest", json.dumps(self.server().call_tool("get_grounded_context", {"query": "brightest light"})))
        self.assertEqual(validate_pack(self.pack), records)
        self.assertIn("1 suggested change waiting", self.cli("validate"))
        self.assertIn("accepted: evidence.lab, " + BRIGHT, self.cli("accept", sid, "--author", "Sam"))
        claim, lab = self.record(BRIGHT), self.record("evidence.lab")
        self.assertEqual({k: claim[k] for k in SECOND}, SECOND)
        for author in (claim["edited_by"], lab["created_by"]): self.assertEqual(author, {"kind": "agent", "id": "bot"})
        for record in (claim, lab): self.assertEqual(record["reviewed_by"], {"kind": "human", "name": "Sam"})
        self.assertEqual(list((self.pack / "suggestions").iterdir()), [])

    def test_reject_leaves_the_records_alone(self):
        before = self.files()
        self.assertIn("rejected", self.cli("reject", self.suggest(id=BRIGHT, changes={"confidence": 0.1})))
        self.assertEqual(self.files(), before)

    def test_public_changes_can_be_suggested_and_are_marked(self):
        self.suggest(id=RAIN, changes={"confidence": 0.8})
        self.suggest(id=BRIGHT, changes={"visibility": "public"})
        text = self.cli("review")
        self.assertEqual(text.count("PUBLIC"), 2)

    def test_the_other_limits_still_apply(self):
        for pattern, arguments in (("unavailable", {"id": "org.tessamark", "changes": {"title": "x"}}), ("unavailable", {"id": BRIGHT, "changes": {"related": ["org.tessamark"]}}), ("cannot be set", {"id": BRIGHT, "changes": {"reviewed_by": {"kind": "human", "name": "Sam"}}}),
                                   ("cannot be set", {"add": [{**LAB, "reviewed_by": {"kind": "human", "name": "Sam"}}]}), ("tools, procedures", {"add": [{**LAB, "type": "tool"}]}), ("needs supported_by", {"id": BRIGHT, "changes": {"epistemic_status": "observed", "supported_by": None}}),
                                   ("exceeds", {"add": [{**LAB, "visibility": "confidential"}]}), ("unavailable", {"id": BRIGHT, "changes": SECOND}), ("both", {}), ("go together", {"id": BRIGHT}), ("reason", {"reason": " ", "add": [LAB]}), ("not available", {"add": [LAB, LAB]}),
                                   ("", {"add": [{k: v for k, v in LAB.items() if k != "id"}]}), ("", {"add": ["x"]}), ("", {"add": "x"}), ("", {"add": [{**LAB, "id": "evidence.../../x"}]}), ("", {"id": BRIGHT, "changes": {"mystery": 1}})):
            with self.subTest(arguments): self.refused(pattern, lambda: self.suggest(**arguments))

    def test_a_stale_suggestion_is_refused(self):
        sid = self.suggest(id=BRIGHT, changes={"confidence": 0.9})
        self.cli("update", BRIGHT, '{"claim_text": "Not the brightest."}', "--author", "Sam")
        before = self.files()
        self.assertIn("has changed since", self.cli("accept", sid, "--author", "Sam"))
        self.assertEqual(self.files(), before)

    def test_the_same_suggestion_waits_once(self):
        self.suggest(id=BRIGHT, changes={"confidence": 0.9})
        self.refused("already waiting", lambda: self.suggest(id=BRIGHT, changes={"confidence": 0.9}, reason="Again."))
        self.suggest(id=BRIGHT, changes={"confidence": 0.8})
        self.assertEqual(len(list((self.pack / "suggestions").iterdir())), 2)

    def test_hidden_links_survive_and_are_not_shown(self):
        path = next(self.pack.rglob(BRIGHT + "*"))
        path.write_text(path.read_text().replace("  - evidence.forum-post", "  - evidence.forum-post\n  - opportunity.tessamark.retail"))
        reply = json.dumps(self.server().call_tool("suggest_change", {"reason": "r", "id": BRIGHT, "changes": {"supported_by": ["evidence.battery-test"]}}))
        self.assertNotIn("tessamark", reply)
        self.assertNotIn("tessamark", render(self.pack, "private"))
        self.cli("accept", json.loads(reply)["suggestion"], "--author", "Sam")
        self.assertEqual(self.record(BRIGHT)["supported_by"], ["evidence.battery-test", "opportunity.tessamark.retail"])

    def test_tampered_files_are_checked_again(self):
        sid = self.suggest(id=BRIGHT, changes={"confidence": 0.9})
        path = self.pack / "suggestions" / f"{sid}.md"
        original = path.read_text()
        for old, new in (("  confidence: 0.9", "  runner: mdfind"), ("  confidence: 0.9", "  confidence: 9"), ("suggested:", "mystery: 1\nsuggested:"), ("clearance: private", "clearance: secret")):
            path.write_text(original.replace(old, new))
            before = self.files()
            self.assertIn("error", self.cli("accept", sid, "--author", "Sam"))
            self.assertEqual(self.files(), before)
        self.assertIn("no suggestion", self.cli("accept", "../knowledge/claims/" + BRIGHT, "--author", "Sam"))

    def test_review_walks_through_and_accepts_only_what_was_shown(self):
        self.suggest(id=BRIGHT, changes={"confidence": 0.9})
        self.suggest(id=RAIN, changes={"confidence": 0.8})
        self.suggest(add=[LAB])
        text = self.cli("review", "--author", "Sam", answers=["what", "a", "r", "s"])
        self.assertIn("now    0.4", text)
        self.assertEqual((self.record(BRIGHT)["confidence"], self.record(RAIN)["confidence"]), (0.9, 0.9))
        self.assertEqual(len(list((self.pack / "suggestions").iterdir())), 1)
        path = next((self.pack / "suggestions").iterdir())

        def swap(_):
            path.write_text(path.read_text().replace("Second of seven", "First of seven"))
            return "a"
        self.assertIn("edited while", self.cli("review", "--author", "Sam", answers=mock.Mock(side_effect=swap)))

    def test_text_cannot_fake_the_terminal(self):
        self.suggest(reason="ok\x1b[2J\u202e\n2 of 2  fine", id=BRIGHT, changes={"claim_text": "a\x1b[1Ab"})
        text = self.cli("review")
        self.assertFalse({"\x1b", "\u202e"} & set(text))
        self.assertNotIn("\n2 of 2", text)

    def test_awkward_values_round_trip(self):
        changes = {"claim_text": "a: b\n\n- c # d\n---", "title": "yes", "review_on": None, "tags": ["1", "null"], "confidence": 1, "value": {"a": [1, None]}}
        self.cli("accept", self.suggest(reason="---\nx: y\r\nz", id=BRIGHT, changes=changes), "--author", "Sam")
        record = self.record(BRIGHT)
        self.assertEqual({k: record.get(k) for k in changes}, changes)

    def test_later_edits_drop_the_approval(self):
        self.cli("accept", self.suggest(id=BRIGHT, changes={"confidence": 0.9}), "--author", "Sam")
        self.server(allow_write=True).call_tool("update_record", {"id": BRIGHT, "changes": {"confidence": 0.95}})
        self.assertNotIn("reviewed_by", self.record(BRIGHT))

    def test_view_shows_suggestions_by_clearance_and_never_in_public(self):
        data = lambda audience: json.loads(re.search(r"const data = (.*);\n", render(self.pack, audience))[1])["suggestions"]
        self.suggest("confidential", id=BRIGHT, changes={"confidence": 0.1})
        self.assertEqual([len(data(a)) for a in ("public", "private", "confidential")], [0, 0, 1])
        self.suggest("public", id=RAIN, changes={"confidence": 0.1})
        self.assertEqual([len(data(a)) for a in ("public", "private", "confidential")], [0, 1, 2])


class JsonPackSuggestionTests(SuggestionTests):
    source = "tests/fixtures/product-v1"

    def test_hidden_links_survive_and_are_not_shown(self): pass  # the same code path; that test edits Markdown


class ConflictTests(Case):
    def flag(self, one, other): self.cli("update", one, json.dumps({"contradicts": [other]}), "--author", "Sam")

    def test_both_sides_show_the_conflict_until_one_is_replaced(self):
        self.flag(BRIGHT, RAIN)
        server = self.server()
        for one, other in ((BRIGHT, RAIN), (RAIN, BRIGHT)):
            self.assertEqual(server.call_tool("get_object", {"id": one})["conflicts_with"], [other])
            item = next(i for i in server.call_tool("get_grounded_context", {"query": "glowpost brightest heavy rain"})["items"] if i["id"] == one)
            self.assertEqual(item["conflicts_with"][0]["id"], other)
            self.assertIn("text", item["conflicts_with"][0])
        self.assertEqual(server.call_tool("get_context", {"query": "heavy rain", "limit": 1}).count("[conflicts with"), 1)
        self.assertIn("Conflicts with", render(self.pack, "private"))
        self.cli("add", json.dumps({"id": "claim.new", "type": "claim", "title": "New", "claim_text": "Second.", "confidence": 0.9, "visibility": "private", "epistemic_status": "asserted", "supersedes": [BRIGHT]}), "--author", "Sam")
        self.assertNotIn("conflicts_with", server.call_tool("get_object", {"id": RAIN}))
        self.assertEqual(server.call_tool("get_object", {"id": BRIGHT})["superseded_by"], ["claim.new"])

    def test_a_hidden_conflict_neither_shows_nor_hides_anything(self):
        out = self.pack.parent / "out"
        before = build(self.pack, out, "public")
        self.flag(BRIGHT, "claim.glowpost.battery-life")
        self.assertEqual(build(self.pack, out, "public"), before)
        self.assertNotIn("conflicts", json.dumps(self.server("public").call_tool("list_objects", {})))
        hidden = [{"id": "claim.a", "visibility": "public"}, {"id": "claim.b", "visibility": "private", "contradicts": ["claim.a"]}]
        self.assertEqual([o["id"] for o in visible_graph(hidden, "public")], ["claim.a"])

    def test_agents_can_suggest_a_flag(self):
        self.cli("accept", self.suggest(id=RAIN, changes={"contradicts": [BRIGHT]}), "--author", "Sam")
        self.assertEqual(self.server().call_tool("get_object", {"id": BRIGHT})["conflicts_with"], [RAIN])

    def test_a_record_cannot_contradict_itself(self):
        self.refused("itself", lambda: self.suggest(id=BRIGHT, changes={"contradicts": [BRIGHT]}))

    def test_generated_context_marks_both(self):
        self.flag(BRIGHT, RAIN)
        self.assertEqual(markdown_context(validate_pack(self.pack), "x").count("[conflicts with"), 2)


class ExampleTests(unittest.TestCase):
    def test_the_shipped_suggestion_can_be_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "pack"
            shutil.copytree(ROOT / "examples/product", pack)
            sid = next((pack / "suggestions").glob("*.md")).stem
            with contextlib.redirect_stdout(io.StringIO()) as out: main(["accept", str(pack), sid, "--author", "Sam"])
            self.assertIn(BRIGHT, out.getvalue())
            validate_pack(pack)


if __name__ == "__main__": unittest.main()
