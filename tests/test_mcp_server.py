import io
import json
import tempfile
import unittest
from pathlib import Path

from claimrepo.core import ClaimRepoError
from claimrepo.mcp_server import ClaimRepoMCP

ROOT = Path(__file__).resolve().parents[1]


class MCPServerTests(unittest.TestCase):
    def setUp(self):
        self.server = ClaimRepoMCP(ROOT / "examples/acme")

    def test_initialize_and_tool_discovery(self):
        initialized = self.server.handle({"jsonrpc":"2.0","id":1,"method":"initialize","params":{}})
        self.assertEqual(initialized["result"]["serverInfo"]["name"], "claimrepo")
        listed = self.server.handle({"jsonrpc":"2.0","id":2,"method":"tools/list"})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertIn("search_knowledge", names)
        self.assertIn("get_grounded_context", names)
        self.assertNotIn("run_capability", names)

    def test_grounded_context_resolves_visible_evidence(self):
        result = self.server.grounded_context("widget launch", "private")
        claim = next(item for item in result["items"] if item["id"] == "claim.alex-launched-widget")
        self.assertEqual(claim["supported_by"][0]["id"], "evidence.acme-release-note")

    def test_search_includes_relationship_identifiers(self):
        matches = self.server.search("alex example", "private")
        self.assertIn("claim.alex-launched-widget", {item["id"] for item in matches})

    def test_grounded_context_hides_private_evidence(self):
        result = self.server.grounded_context("widget launch", "public")
        claim = next(item for item in result["items"] if item["id"] == "claim.alex-launched-widget")
        self.assertEqual(claim["supported_by"], [])

    def test_visibility_is_enforced_for_objects_and_resources(self):
        private_id = "evidence.acme-release-note"
        denied = self.server.handle({"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_object","arguments":{"id":private_id,"audience":"public"}}})
        self.assertIn("error", denied)
        private = self.server.read_resource("claimrepo://context/private")
        public = self.server.read_resource("claimrepo://context/public")
        self.assertIn(private_id, private["text"])
        self.assertNotIn(private_id, public["text"])
        with self.assertRaises(Exception): self.server.read_resource("claimrepo://context/confidential")

    def test_withheld_record_is_unavailable_to_every_tool(self):
        server = ClaimRepoMCP(ROOT / "examples/product")
        with self.assertRaises(ClaimRepoError): server.call_tool("get_object", {"id": "org.tessamark"})
        for name, arguments in (("list_objects", {}), ("search_knowledge", {"query": "tessamark retail"}), ("get_grounded_context", {"query": "glowpost"})):
            result = server.call_tool(name, arguments)
            self.assertNotIn("org.tessamark", json.dumps(result))

    def test_stdio_uses_json_lines_and_ignores_notifications(self):
        source = io.StringIO('\n'.join([
            json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}),
            json.dumps({"jsonrpc":"2.0","id":7,"method":"ping"}),
        ]) + '\n')
        sink = io.StringIO()
        self.server.serve(source, sink)
        responses = sink.getvalue().splitlines()
        self.assertEqual(len(responses), 1)
        self.assertEqual(json.loads(responses[0])["id"], 7)


if __name__ == "__main__": unittest.main()
