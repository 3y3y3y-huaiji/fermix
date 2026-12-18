"""Contract tests for the standalone pure-Fermix `fermix-lsp` server."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOL_DIR = Path(__file__).resolve().parent.parent


def _load_build_module():
    spec = importlib.util.spec_from_file_location("fermix_lsp_build", TOOL_DIR / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_tool = _load_build_module().build_tool


def frame(message: dict[str, Any]) -> bytes:
    body = json.dumps(message).encode("utf-8")
    return b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body


class LspClient:
    def __init__(self, binary: Path) -> None:
        self.proc = subprocess.Popen(
            [str(binary), "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.next_id = 1

    def notify(self, method: str, params: Any) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(frame({"jsonrpc": "2.0", "method": method, "params": params}))
        self.proc.stdin.flush()

    def request(self, method: str, params: Any) -> dict[str, Any]:
        assert self.proc.stdin is not None
        rid = self.next_id
        self.next_id += 1
        self.proc.stdin.write(
            frame({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        )
        self.proc.stdin.flush()
        while True:
            msg = self.read_message()
            if msg.get("id") == rid:
                return msg

    def read_message(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        headers: dict[str, str] = {}
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("LSP server closed stdout before sending a complete message")
            if line in (b"\r\n", b"\n"):
                break
            key, value = line.decode("ascii").split(":", 1)
            headers[key.strip().lower()] = value.strip()
        length = int(headers["content-length"])
        body = self.proc.stdout.read(length)
        if len(body) != length:
            raise RuntimeError("truncated LSP message")
        return json.loads(body.decode("utf-8"))

    def wait_notification(self, method: str) -> dict[str, Any]:
        while True:
            msg = self.read_message()
            if msg.get("method") == method:
                return msg

    def close(self) -> int:
        try:
            self.request("shutdown", None)
            self.notify("exit", None)
        finally:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
        rc = self.proc.wait(timeout=10)
        if self.proc.stdout is not None:
            self.proc.stdout.close()
        if self.proc.stderr is not None:
            self.proc.stderr.close()
        return rc


class FermixLspContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="fermix_lsp_test_")
        cls.work = Path(cls._tmp.name)
        cls.binary = build_tool(cls.work / "fermix-lsp", cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self.client = LspClient(self.binary)
        self.uri = "file:///workspace/sample.fmx"

    def tearDown(self) -> None:
        try:
            self.client.close()
        except Exception:
            self.client.proc.kill()

    def test_initialize_capabilities(self) -> None:
        resp = self.client.request("initialize", {"processId": None, "capabilities": {}})
        caps = resp["result"]["capabilities"]
        self.assertTrue(caps["definitionProvider"])
        self.assertTrue(caps["hoverProvider"])
        self.assertTrue(caps["completionProvider"])
        self.assertTrue(caps["documentSymbolProvider"])
        self.assertTrue(caps["codeActionProvider"])
        self.assertIn(".", caps["completionProvider"]["triggerCharacters"])
        self.assertIn("textDocumentSync", caps)

    def test_diagnostics_published_for_syntax_and_receiver_mode_errors(self) -> None:
        bad = (
            "module bad;\n"
            "fn main() -> i32 {\n"
            "    let x: i64 = 1\n"
            "    let v: Vec[i64] = vec_new.[i64]();\n"
            "    v.push(1);\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": bad}},
        )
        msg = self.client.wait_notification("textDocument/publishDiagnostics")
        self.assertEqual(msg["params"]["uri"], self.uri)
        diags = msg["params"]["diagnostics"]
        codes = {d.get("code") for d in diags}
        self.assertIn("E0101", codes)
        self.assertIn("E1007", codes)
        e1007 = next(d for d in diags if d.get("code") == "E1007")
        self.assertIn(".inout.", e1007["message"])

    def test_definition_returns_function_location(self) -> None:
        doc = (
            "module defs;\n"
            "fn add(a: i64, b: i64) -> i64 {\n"
            "    return a + b;\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    let n: i64 = add(1, 2);\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        self.client.wait_notification("textDocument/publishDiagnostics")
        line = doc.splitlines()[5]
        col = line.index("add(") + 1
        resp = self.client.request(
            "textDocument/definition",
            {"textDocument": {"uri": self.uri}, "position": {"line": 5, "character": col}},
        )
        result = resp["result"]
        self.assertIsNotNone(result)
        self.assertEqual(result["uri"], self.uri)
        self.assertEqual(result["range"]["start"]["line"], 1)
        self.assertEqual(result["range"]["start"]["character"], 3)

    def test_hover_function_signature_and_binding_type(self) -> None:
        doc = (
            "module hov;\n"
            "fn add(a: i64, b: i64) -> i64 { return a + b; }\n"
            "fn main() -> i32 {\n"
            "    var v: Vec[i64] = vec_new.[i64]();\n"
            "    let w = vec_new.[u8]();\n"
            "    let n: i64 = add(1, 2);\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        self.client.wait_notification("textDocument/publishDiagnostics")
        lines = doc.splitlines()

        fn_resp = self.client.request(
            "textDocument/hover",
            {"textDocument": {"uri": self.uri}, "position": {"line": 5, "character": 18}},
        )
        fn_value = fn_resp["result"]["contents"]["value"]
        self.assertIn("fn add(a: i64, b: i64) -> i64", fn_value)

        var_col = lines[3].index("v:")
        var_resp = self.client.request(
            "textDocument/hover",
            {"textDocument": {"uri": self.uri}, "position": {"line": 3, "character": var_col}},
        )
        self.assertIn("var v: Vec[i64]", var_resp["result"]["contents"]["value"])

        w_col = lines[4].index("w =")
        w_resp = self.client.request(
            "textDocument/hover",
            {"textDocument": {"uri": self.uri}, "position": {"line": 4, "character": w_col}},
        )
        self.assertIn("let w: Vec[u8]", w_resp["result"]["contents"]["value"])

    def test_completion_after_vec_dot_offers_inout_and_sink_methods(self) -> None:
        doc = (
            "module comp;\n"
            "fn main() -> i32 {\n"
            "    var vec: Vec[i64] = vec_new.[i64]();\n"
            "    vec.\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        self.client.wait_notification("textDocument/publishDiagnostics")
        line = doc.splitlines()[3]
        col = line.index("vec.") + 4
        resp = self.client.request(
            "textDocument/completion",
            {"textDocument": {"uri": self.uri}, "position": {"line": 3, "character": col}},
        )
        items = resp["result"]
        self.assertIsInstance(items, list)
        labels = {item["label"] for item in items}
        for expected in (
            "len",
            "cap",
            "is_empty",
            "get",
            "inout.push",
            "inout.pop",
            "inout.set",
            "inout.swap",
            "inout.clear",
            "sink.drop",
        ):
            self.assertIn(expected, labels)
        self.assertTrue(any(item["label"].startswith("inout.") for item in items))
        self.assertTrue(any(item["label"].startswith("sink.") for item in items))
        serialized = json.dumps(items)
        self.assertIn(".inout.", serialized)
        self.assertIn(".sink.", serialized)

    def test_completion_infers_container_types_and_struct_fields(self) -> None:
        doc = (
            "module comp2;\n"
            "struct Point {\n"
            "    pub x: i64,\n"
            "    pub y: i64,\n"
            "}\n"
            "fn main() -> i32 {\n"
            "    var v: Vec[i64] = vec_new.[i64]();\n"
            "    let m = hashmap_new.[i64, i64]();\n"
            "    var rb: RingBuf[u8] = ringbuf_new.[u8](4);\n"
            "    var pt: Point = Point.{ x: 1, y: 2 };\n"
            "    v.\n"
            "    m.\n"
            "    rb.\n"
            "    pt.\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        self.client.wait_notification("textDocument/publishDiagnostics")
        lines = doc.splitlines()
        expectations = {
            10: {"len", "cap", "is_empty", "get", "inout.push", "inout.pop", "sink.drop"},
            11: {"len", "cap", "is_empty", "get", "contains", "inout.put", "inout.remove", "sink.drop"},
            12: {"len", "cap", "is_empty", "is_full", "peek", "inout.push", "inout.pop", "sink.drop"},
        }
        for line, expected_labels in expectations.items():
            col = lines[line].index(".") + 1
            resp = self.client.request(
                "textDocument/completion",
                {"textDocument": {"uri": self.uri}, "position": {"line": line, "character": col}},
            )
            items = resp["result"]
            labels = {item["label"] for item in items}
            self.assertTrue(expected_labels.issubset(labels), f"line {line}: {labels}")
            self.assertTrue(all(item.get("kind") == 2 for item in items))

        pt_col = lines[13].index(".") + 1
        pt_resp = self.client.request(
            "textDocument/completion",
            {"textDocument": {"uri": self.uri}, "position": {"line": 13, "character": pt_col}},
        )
        fields = pt_resp["result"]
        self.assertEqual({item["label"] for item in fields}, {"x", "y"})
        self.assertTrue(all(item.get("kind") == 5 for item in fields))

    def test_document_symbol_lists_top_level_declarations(self) -> None:
        doc = (
            "module syms;\n"
            "struct Point { x: i64, y: i64 }\n"
            "enum Color { Red, Blue }\n"
            "interface Show { fn show(self: Point) -> i64; }\n"
            "const LIMIT: i64 = 10;\n"
            "type Alias = Point;\n"
            "fn add(a: i64, b: i64) -> i64 { return a + b; }\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        self.client.wait_notification("textDocument/publishDiagnostics")
        resp = self.client.request(
            "textDocument/documentSymbol",
            {"textDocument": {"uri": self.uri}},
        )
        symbols = resp["result"]
        self.assertIsInstance(symbols, list)
        by_name = {entry["name"]: entry for entry in symbols}
        self.assertEqual(
            {name: entry["kind"] for name, entry in by_name.items()},
            {
                "Point": 23,
                "Color": 10,
                "Show": 11,
                "LIMIT": 14,
                "Alias": 5,
                "add": 12,
            },
        )
        self.assertEqual(by_name["add"]["range"]["start"]["line"], 6)
        self.assertEqual(by_name["add"]["selectionRange"]["start"]["character"], 3)

    def test_code_action_quick_fixes_e1007_receiver_modes(self) -> None:
        doc = (
            "module fixes;\n"
            "fn main() -> i32 {\n"
            "    var vec: Vec[i64] = vec_new.[i64]();\n"
            "    vec.push(1);\n"
            "    vec.drop();\n"
            "    return 0;\n"
            "}\n"
        )
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        diagnostics = self.client.wait_notification("textDocument/publishDiagnostics")["params"]["diagnostics"]
        e1007 = [d for d in diagnostics if d.get("code") == "E1007"]
        self.assertEqual(len(e1007), 2)
        for diag in e1007:
            resp = self.client.request(
                "textDocument/codeAction",
                {
                    "textDocument": {"uri": self.uri},
                    "range": diag["range"],
                    "context": {"diagnostics": [diag]},
                },
            )
            actions = resp["result"]
            self.assertEqual(len(actions), 1)
            action = actions[0]
            self.assertEqual(action["kind"], "quickfix")
            edits = action["edit"]["changes"][self.uri]
            self.assertEqual(len(edits), 1)
            if ".inout." in diag["message"]:
                self.assertIn(".inout.", action["title"])
                self.assertEqual(edits[0]["newText"], ".inout.push")
            else:
                self.assertIn(".sink.", action["title"])
                self.assertEqual(edits[0]["newText"], ".sink.drop")

    def test_did_change_and_close_lifecycle(self) -> None:
        doc = "module ok;\nfn main() -> i32 { return 0; }\n"
        self.client.notify(
            "textDocument/didOpen",
            {"textDocument": {"uri": self.uri, "languageId": "fermix", "version": 1, "text": doc}},
        )
        first = self.client.wait_notification("textDocument/publishDiagnostics")
        self.assertEqual(first["params"]["diagnostics"], [])

        bad = "module bad;\nfn main() -> i32 {\n    let x: i64 = 1\n    return 0;\n}\n"
        self.client.notify(
            "textDocument/didChange",
            {
                "textDocument": {"uri": self.uri, "version": 2},
                "contentChanges": [{"text": bad}],
            },
        )
        second = self.client.wait_notification("textDocument/publishDiagnostics")
        self.assertTrue(
            any(d.get("code") == "E0101" for d in second["params"]["diagnostics"])
        )

        self.client.notify("textDocument/didClose", {"textDocument": {"uri": self.uri}})
        closed = self.client.wait_notification("textDocument/publishDiagnostics")
        self.assertEqual(closed["params"]["diagnostics"], [])


if __name__ == "__main__":
    unittest.main()
