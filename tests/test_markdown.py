import contextlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from claimrepo.cli import main
from claimrepo.core import REFERENCE_FIELDS, SINGLE_REFERENCE_FIELDS, ClaimRepoError, object_schema, validate_pack
from claimrepo.markdown import MarkdownError, read_record, write_record
from claimrepo.mcp_server import ClaimRepoMCP
from claimrepo.view import render

ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "tests/fixtures/product-v1"
CLAIM = {"id": "claim.glowpost.beam", "type": "claim", "title": "Beam", "claim_text": "Lights 80 metres.\n\nTested once.", "confidence": 0.8, "epistemic_status": "asserted"}
HEAD = "---\nid: claim.a\ntype: claim\n"


def read(text): return read_record(text, object_schema(), REFERENCE_FIELDS | SINGLE_REFERENCE_FIELDS)


class FormatTests(unittest.TestCase):
    def test_awkward_text_survives(self):
        for text in ("yes", "null", "2026", "1.5", "a: b", "a #b", "#a", "- a", "[a]", "{a}", "it's", '"q"', " a ", "a\nb", "---", "", "é—😀", "a\\nb", "https://x.y/z?a=1#b", "@a", "key:", "a\r\nb", "\n\na"):
            for field in ("title", "claim_text", "rationale"):
                record = {"id": "claim.a", "type": "claim", "title": "T", field: text, "tags": [text, "b"], "value": {"n": [1, {"t": text}]}}
                self.assertEqual(read(write_record(record, list(object_schema()["properties"]))), record)

    def test_styles_other_tools_write(self):
        record = read(HEAD + "title: 2026\r\n# a comment\nconfidence: 0.9 # sure\ntags: [a, b]\nrelated:\n- \"[[claim.b]]\"\n- '[[claim.c|See C]]'\nsubject: [[project.p]]\nsummary:\ncreated_by:\n  kind: agent\n  id: bot\n  model: 5\nrationale: |-\n  Two\n\n  lines\n---\nText\n")
        self.assertEqual(record, {"id": "claim.a", "type": "claim", "title": "2026", "confidence": 0.9, "tags": ["a", "b"], "related": ["claim.b", "claim.c"], "subject": "project.p",
                                  "created_by": {"kind": "agent", "id": "bot", "model": "5"}, "rationale": "Two\n\nlines", "claim_text": "Text"})

    def test_unclear_fields_are_errors_not_guesses(self):
        for fields, message in (("title: a: b", "colon"), ("title: a\ntitle: b", "twice"), ("title: 'a", "not closed"), ("title: &x a", "quotes"), ("title: >\n  a", "quotes|one line"), ("title: a\n  b", "one line"),
                                ("nonsense", "cannot read"), ("value: {a: b}", "JSON"), ("tags:\n\t- a", "spaces"), ("claim_text: a", "both")):
            with self.subTest(fields), self.assertRaisesRegex(MarkdownError, message): read(HEAD + fields + "\n---\nText\n")
        for text in ("Just a note.", HEAD): self.assertRaises(MarkdownError, read, text)


class PackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack = Path(tmp.name) / "pack"
        shutil.copytree(ROOT / "examples/product", self.pack)
        self.rain = self.pack / "knowledge/claims/claim.glowpost.rain.md"

    def server(self, **options): return ClaimRepoMCP(self.pack, None, "private", "private", **{"allow_write": True, **options})

    def test_both_formats_hold_the_same_records(self):
        self.assertEqual(validate_pack(V1), validate_pack(self.pack))

    def test_agents_add_markdown(self):
        server = self.server()
        server.call_tool("add_record", {"record": CLAIM})
        text = (self.pack / "knowledge/added/claim.glowpost.beam.md").read_text()
        self.assertTrue(text.startswith("---\nid: claim.glowpost.beam\n") and text.endswith("---\n\nLights 80 metres.\n\nTested once.\n"))
        self.assertEqual(server.call_tool("get_object", {"id": CLAIM["id"]})["claim_text"], CLAIM["claim_text"])

    def test_updates_leave_other_lines_alone(self):
        path = self.pack / "knowledge/claims/claim.glowpost.brightest.md"
        path.write_text(path.read_text().replace("confidence: 0.4", "# a guess\nconfidence: 0.4").replace("  - evidence.forum-post", '  - "[[evidence.forum-post]]"'))
        before = path.read_text().splitlines()
        self.server().call_tool("update_record", {"id": "claim.glowpost.brightest", "changes": {"confidence": 0.2, "review_on": None, "claim_text": "It came second."}})
        after = path.read_text().splitlines()
        self.assertEqual([line for line in before if line not in after], ["confidence: 0.4", "review_on: 2026-04-01", "updated: 2026-02-02", "Glowpost is the brightest light in its price range."])
        self.assertIn("# a guess", after)
        self.assertEqual(after[-1], "It came second.")

    def test_windows_line_endings_are_kept(self):
        self.rain.write_bytes(self.rain.read_bytes().replace(b"\n", b"\r\n"))
        self.server(allow_public_write=True).call_tool("update_record", {"id": "claim.glowpost.rain", "changes": {"confidence": 0.7}})
        data = self.rain.read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))

    def test_protections_still_apply(self):
        before = {p: p.read_bytes() for p in self.pack.rglob("*") if p.is_file()}
        for name, arguments in (("update_record", {"id": "claim.glowpost.rain", "changes": {"claim_text": "Fine underwater."}}), ("update_record", {"id": "org.tessamark", "changes": {"title": "x"}}),
                                ("add_record", {"record": {**CLAIM, "visibility": "public"}}), ("add_record", {"record": {**CLAIM, "epistemic_status": "observed"}}), ("add_record", {"record": {**CLAIM, "id": "claim.../x"}})):
            with self.assertRaises(ClaimRepoError): self.server().call_tool(name, arguments)
        self.assertEqual(before, {p: p.read_bytes() for p in self.pack.rglob("*") if p.is_file()})

    def test_broken_files_are_reported_by_name(self):
        (self.pack / "knowledge/README.md").write_text("Ignored.")
        (self.pack / "knowledge/.trash").mkdir()
        (self.pack / "knowledge/.trash/old.md").write_text("Ignored.")
        validate_pack(self.pack)
        for name, text, message in (("note.md", "A stray note.", "note.md: not a record"), ("wrong.md", self.rain.read_text(), "file name has to match"), ("old.yaml", "[]", "still .yaml")):
            path = self.pack / "knowledge" / name
            path.write_text(text)
            with self.subTest(name), self.assertRaisesRegex(ClaimRepoError, message): validate_pack(self.pack)
            path.unlink()

    def test_running_server_sees_markdown_edits(self):
        server = self.server(allow_write=False)
        self.rain.write_text(self.rain.read_text().replace("heavy rain", "a monsoon"))
        self.assertIn("monsoon", server.call_tool("get_object", {"id": "claim.glowpost.rain"})["claim_text"])


class ConvertTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack = Path(tmp.name) / "pack"
        shutil.copytree(V1, self.pack)

    def git(self, *args): subprocess.run(["git", "-C", str(self.pack), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True, capture_output=True)

    def convert(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            try: main(["convert", str(self.pack)])
            except SystemExit: return errors.getvalue()

    def test_convert_needs_a_committed_pack_and_loses_nothing(self):
        before = validate_pack(self.pack)
        files = sorted(self.pack.rglob("*.yaml"))
        self.assertIn("commit the pack", self.convert())
        self.git("init", "-q"); self.git("add", "-A"); self.git("commit", "-qm", "x")
        (self.pack / "work/tasks.yaml").write_text((self.pack / "work/tasks.yaml").read_text() + "\n")
        self.assertIn("commit the pack", self.convert())
        self.assertEqual(files, sorted(self.pack.rglob("*.yaml")))
        self.git("commit", "-qam", "y")
        self.assertIsNone(self.convert())
        self.assertEqual(validate_pack(self.pack), before)
        self.assertEqual([p.name for p in self.pack.rglob("*.yaml")], ["claimrepo.yaml"])
        self.assertIn("already uses Markdown", self.convert())


class ViewTests(unittest.TestCase):
    def data(self, page): return json.loads(re.search(r"const data = (.*);\n", page)[1])

    def test_page_holds_only_what_the_audience_may_see(self):
        for audience, count in (("public", 5), ("private", 12), ("confidential", 16)):
            page = render(ROOT / "examples/product", audience)
            self.assertEqual(len(self.data(page)["records"]), count)
            self.assertEqual("tessamark" in page.lower(), audience == "confidential")
            self.assertNotRegex(page, r'(src|href)="http')

    def test_record_text_cannot_become_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "pack"
            shutil.copytree(ROOT / "examples/product", pack)
            path = pack / "knowledge/claims/claim.glowpost.rain.md"
            path.write_text(path.read_text() + "</script><script>alert(1)</script>/*DATA*/null\n")
            page = render(pack, "public")
            self.assertEqual(page.count("<script>"), 1)
            self.assertTrue(any("alert(1)" in r.get("claim_text", "") for r in self.data(page)["records"]))


if __name__ == "__main__": unittest.main()
