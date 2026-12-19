import json
import tempfile
import unittest
from pathlib import Path

from claimrepo.core import ClaimRepoError, build, validate_pack, visible_graph

ROOT = Path(__file__).resolve().parents[1]


class CoreTests(unittest.TestCase):
    def test_example_validates_and_build_is_deterministic(self):
        pack = ROOT / "examples" / "acme"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            first = build(pack, out, "private")
            second = build(pack, out, "private")
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertEqual(first["objects"], 6)

    def test_public_filter_removes_private_evidence_and_reference(self):
        objects = validate_pack(ROOT / "examples" / "acme")
        public = visible_graph(objects, "public")
        ids = {o["id"] for o in public}
        self.assertNotIn("evidence.acme-release-note", ids)
        claim = next(o for o in public if o["type"] == "claim")
        self.assertEqual(claim["supported_by"], [])

    def test_product_example_audiences(self):
        objects = validate_pack(ROOT / "examples" / "product")
        views = {a: {o["id"]: o for o in visible_graph(objects, a)} for a in ("public", "private", "confidential")}
        self.assertEqual({a: len(v) for a, v in views.items()}, {"public": 5, "private": 12, "confidential": 16})
        self.assertEqual(views["public"]["claim.glowpost.battery-life"]["supported_by"], [])
        self.assertNotIn("claim.glowpost.brightest", views["public"])
        self.assertNotIn("constraint.glowpost.unit-cost", views["private"])

    def test_record_exposed_only_by_hidden_records_is_withheld(self):
        pack = ROOT / "examples" / "product"
        with tempfile.TemporaryDirectory() as tmp:
            for audience in ("public", "private"):
                self.assertEqual(build(pack, Path(tmp), audience)["withheld"], ["org.tessamark"])
                for name in ("knowledge.json", "model-context.md"):
                    self.assertNotIn("tessamark", (Path(tmp) / name).read_text().lower())
            self.assertEqual(build(pack, Path(tmp), "confidential")["withheld"], [])

    def test_visible_links_and_standalone_records_are_kept(self):
        objects = [
            {"id": "org.a", "visibility": "public"},
            {"id": "project.a", "visibility": "public", "organization": "org.a"},
            {"id": "org.standalone", "visibility": "public"},
            {"id": "opportunity.a", "visibility": "confidential", "organization": "org.a", "project": "project.a"},
        ]
        self.assertEqual([o["id"] for o in visible_graph(objects, "public")], ["org.a", "project.a", "org.standalone"])

    def test_folder_without_manifest_fails_usefully(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ClaimRepoError, "no claimrepo.yaml"): validate_pack(Path(tmp))

    def test_invalid_shape_and_relationship_fail_usefully(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "knowledge").mkdir()
            (root / "claimrepo.yaml").write_text('{"format_version":1}')
            bad = {"id":"bad","type":"person","title":"Bad","visibility":"secret","epistemic_status":"asserted","created":"nope","updated":"2026-01-01","mystery":1,"related":["person.missing"]}
            (root / "knowledge" / "bad.yaml").write_text(json.dumps(bad))
            with self.assertRaises(ClaimRepoError) as caught: validate_pack(root)
            message = str(caught.exception)
            for expected in ("does not match", "not one of", "not an ISO date", "unsupported field", "broken relationship"):
                self.assertIn(expected, message)


if __name__ == "__main__": unittest.main()
