import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { FermixLspClient } = require("../out/lspClient.js");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.resolve(__dirname, "..");

function frame(message) {
  const body = Buffer.from(JSON.stringify(message), "utf8");
  return Buffer.concat([
    Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii"),
    body
  ]);
}

test("compiled extension wires snippet completions, document symbols, and code actions", () => {
  const source = fs.readFileSync(path.join(EXT_ROOT, "out/extension.js"), "utf8");
  assert.match(source, /new vscode\.SnippetString\(/);
  assert.match(source, /mapLspCompletionKind/);
  assert.match(source, /registerDocumentSymbolProvider/);
  assert.match(source, /registerCodeActionProvider/);
});

test("extension package manifests declare standalone LSP and formatter integration", () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(EXT_ROOT, "package.json"), "utf8"));
  const props = pkg.contributes.configuration.properties;
  assert.equal(props["fermix.lspPath"].default, "fermix-lsp");
  assert.equal(props["fermix.formatterPath"].default, "fermix-fmt");
  assert.ok(props["fermix.enableLsp"]);
  const commands = pkg.contributes.commands.map((c) => c.command);
  assert.ok(commands.includes("fermix.formatDocument"));
  assert.ok(commands.includes("fermix.restartLanguageServer"));
  assert.equal(pkg.scripts["package"], "npx --yes @vscode/vsce package --no-dependencies");
  assert.ok(fs.existsSync(path.join(EXT_ROOT, ".vscodeignore")));
});

test("FermixLspClient performs initialization, requests, notifications, and diagnostics", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "fermix-lsp-client-"));
  const serverPath = path.join(tmpDir, "fake-lsp.mjs");
  const script = `
import process from "node:process";
function frame(msg) {
  const body = Buffer.from(JSON.stringify(msg), "utf8");
  return Buffer.concat([
    Buffer.from("Content-Length: " + body.length + "\\r\\n\\r\\n", "ascii"),
    body
  ]);
}
let buffer = Buffer.alloc(0);
function handle(msg) {
  if (msg.method === "initialize") {
    process.stdout.write(frame({ jsonrpc: "2.0", id: msg.id, result: { capabilities: { definitionProvider: true } } }));
    return;
  }
  if (msg.method === "textDocument/didOpen") {
    const uri = msg.params.textDocument.uri;
    process.stdout.write(frame({
      jsonrpc: "2.0",
      method: "textDocument/publishDiagnostics",
      params: { uri, diagnostics: [{ range: { start: { line: 0, character: 0 }, end: { line: 0, character: 1 } }, severity: 1, message: "demo" }] }
    }));
    return;
  }
  if (msg.method === "textDocument/definition") {
    process.stdout.write(frame({
      jsonrpc: "2.0",
      id: msg.id,
      result: { uri: "file:///tmp/a.fmx", range: { start: { line: 1, character: 2 }, end: { line: 1, character: 5 } } }
    }));
    return;
  }
  if (msg.method === "textDocument/hover") {
    process.stdout.write(frame({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "no hover" } }));
    return;
  }
  if (msg.method === "shutdown") {
    process.stdout.write(frame({ jsonrpc: "2.0", id: msg.id, result: null }));
  }
  if (msg.method === "exit") {
    process.exit(0);
  }
}
process.stdin.on("data", (chunk) => {
  buffer = Buffer.concat([buffer, chunk]);
  while (true) {
    const idx = buffer.indexOf("\\r\\n\\r\\n");
    if (idx < 0) break;
    const header = buffer.slice(0, idx).toString("ascii");
    const m = /Content-Length:\\s*(\\d+)/i.exec(header);
    if (!m) break;
    const len = Number.parseInt(m[1], 10);
    if (buffer.length < idx + 4 + len) break;
    const body = buffer.slice(idx + 4, idx + 4 + len).toString("utf8");
    buffer = buffer.slice(idx + 4 + len);
    handle(JSON.parse(body));
  }
});
`;
  fs.writeFileSync(serverPath, script, "utf8");
  const diagnostics = [];
  const logs = [];
  const client = new FermixLspClient(process.execPath, [serverPath], tmpDir, {
    onDiagnostics: (uri, items) => diagnostics.push({ uri, items }),
    onLog: (msg) => logs.push(msg)
  });
  try {
    assert.equal(client.start("file:///tmp"), true);
    client.didOpen("file:///tmp/demo.fmx", "fermix", 1, "module demo;");
    const loc = await client.request("textDocument/definition", {
      textDocument: { uri: "file:///tmp/demo.fmx" },
      position: { line: 0, character: 0 }
    });
    assert.equal(loc.uri, "file:///tmp/a.fmx");
    await assert.rejects(() => client.request("textDocument/hover", {}), /no hover/);
    await new Promise((resolve) => setTimeout(resolve, 50));
    assert.equal(diagnostics.length, 1);
    assert.equal(diagnostics[0].uri, "file:///tmp/demo.fmx");
    assert.equal(diagnostics[0].items[0].message, "demo");
  } finally {
    client.dispose();
    await fs.promises.rm(tmpDir, { recursive: true, force: true });
  }
});
