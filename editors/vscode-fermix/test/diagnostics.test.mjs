import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import * as fs from "node:fs/promises";
import * as os from "node:os";
import * as path from "node:path";

const require = createRequire(import.meta.url);
const {
  buildCheckArgs,
  checkDocumentContentWithFermix1,
  formatDiagnosticMessage,
  parseFermixJsonDiagnostics,
  runFermix1Check
} = require("../out/diagnostics.js");

// Real output captured from Stage-1 `fermix1 check --format=json` (bootstrap/seed/fermix1.c).
const REAL_FERMIX1_MULTI_ERROR_OUTPUT = `[
  {"file":"samples/demo.fmx","line":4,"col":9,"code":"E2007","function":"bad","message":"\`raw(Mem)\` requires explicit \`using (Mem)\` capability","hint":"add \`using (Mem)\` to the enclosing function signature"},
  {"file":"samples/demo.fmx","line":3,"col":5,"code":"E1008","function":"bad","message":"cannot assign to immutable \`let\` binding \`x\`","hint":"declare this binding with \`var\` instead of \`let\` if it needs to be mutated"}
]`;

test("buildCheckArgs produces canonical fermix1 check --format=json argv", () => {
  assert.deepEqual(buildCheckArgs("src/main.fmx"), ["check", "--format=json", "src/main.fmx"]);
});

test("parseFermixJsonDiagnostics parses real captured multi-error fermix1 output with hints", () => {
  const result = parseFermixJsonDiagnostics(REAL_FERMIX1_MULTI_ERROR_OUTPUT);
  assert.equal(result.parseError, undefined);
  assert.equal(result.diagnostics.length, 2);

  const [first, second] = result.diagnostics;
  assert.deepEqual(first, {
    file: "samples/demo.fmx",
    line: 4,
    column: 9,
    code: "E2007",
    functionName: "bad",
    message: "`raw(Mem)` requires explicit `using (Mem)` capability",
    hint: "add `using (Mem)` to the enclosing function signature",
    severity: "error"
  });

  assert.deepEqual(second, {
    file: "samples/demo.fmx",
    line: 3,
    column: 5,
    code: "E1008",
    functionName: "bad",
    message: "cannot assign to immutable `let` binding `x`",
    hint: "declare this binding with `var` instead of `let` if it needs to be mutated",
    severity: "error"
  });
});

test("parseFermixJsonDiagnostics accepts both `col` and `column` and handles null/empty hints", () => {
  const raw = JSON.stringify([
    {
      file: "a.fmx",
      line: 10,
      column: 14,
      code: "E1001",
      function: "compute",
      message: "undefined identifier `foo`",
      hint: null
    },
    {
      file: "a.fmx",
      line: 0,
      col: -3,
      code: "W0001",
      function: "",
      message: "unused variable `bar`",
      hint: "   ",
      severity: "warning"
    }
  ]);

  const result = parseFermixJsonDiagnostics(raw);
  assert.equal(result.parseError, undefined);
  assert.equal(result.diagnostics.length, 2);

  assert.equal(result.diagnostics[0].column, 14);
  assert.equal(result.diagnostics[0].hint, null);
  assert.equal(result.diagnostics[0].severity, "error");

  // Non-positive line/col values clamp safely to 1.
  assert.equal(result.diagnostics[1].line, 1);
  assert.equal(result.diagnostics[1].column, 1);
  assert.equal(result.diagnostics[1].functionName, null);
  assert.equal(result.diagnostics[1].hint, null);
  assert.equal(result.diagnostics[1].severity, "warning");
});

test("parseFermixJsonDiagnostics handles empty array and empty stdout cleanly", () => {
  assert.deepEqual(parseFermixJsonDiagnostics("[]"), { diagnostics: [] });
  assert.deepEqual(parseFermixJsonDiagnostics("   \n\t  "), { diagnostics: [] });
});

test("parseFermixJsonDiagnostics is resilient to malformed output and noisy stdout", () => {
  const malformed = parseFermixJsonDiagnostics("{not valid json at all");
  assert.deepEqual(malformed.diagnostics, []);
  assert.equal(typeof malformed.parseError, "string");
  assert.ok(malformed.parseError.length > 0);

  const noisy = parseFermixJsonDiagnostics(
    `[debug] checking file...\n${REAL_FERMIX1_MULTI_ERROR_OUTPUT}\n[debug] done`
  );
  assert.equal(noisy.parseError, undefined);
  assert.equal(noisy.diagnostics.length, 2);
  assert.equal(noisy.diagnostics[0].code, "E2007");

  const mixedEntries = parseFermixJsonDiagnostics(
    JSON.stringify([
      null,
      42,
      { file: "x.fmx", line: 2, col: 3, message: "" },
      { file: "x.fmx", line: 7, col: 2, code: "E1010", message: "type mismatch", hint: "cast to i64" }
    ])
  );
  assert.equal(mixedEntries.parseError, undefined);
  assert.equal(mixedEntries.diagnostics.length, 1);
  assert.equal(mixedEntries.diagnostics[0].code, "E1010");
  assert.equal(mixedEntries.diagnostics[0].hint, "cast to i64");
});

test("formatDiagnosticMessage attaches hint clearly when present", () => {
  const withHint = formatDiagnosticMessage({
    file: "demo.fmx",
    line: 4,
    column: 9,
    code: "E2007",
    functionName: "bad",
    message: "`raw(Mem)` requires explicit `using (Mem)` capability",
    hint: "add `using (Mem)` to the enclosing function signature",
    severity: "error"
  });
  assert.equal(
    withHint,
    "`raw(Mem)` requires explicit `using (Mem)` capability\nhint: add `using (Mem)` to the enclosing function signature"
  );

  const withoutHint = formatDiagnosticMessage({
    file: "demo.fmx",
    line: 1,
    column: 1,
    code: "E1001",
    functionName: null,
    message: "unexpected token",
    hint: null,
    severity: "error"
  });
  assert.equal(withoutHint, "unexpected token");
});

test("runFermix1Check reports ENOENT cleanly when compiler binary is missing", async () => {
  const result = await runFermix1Check(
    "definitely-nonexistent-fermix1-binary-for-test",
    "sample.fmx"
  );
  assert.equal(result.spawnErrorCode, "ENOENT");
  assert.deepEqual(result.diagnostics, []);
});

test("checkDocumentContentWithFermix1 remaps temp file diagnostics back to source path", async () => {
  if (process.platform === "win32") {
    return;
  }

  const tmpDir = await fs.mkdtemp(path.join(os.tmpdir(), "fermix-vscode-test-"));
  const fakeCompiler = path.join(tmpDir, "fake-fermix1.sh");
  const script = [
    "#!/usr/bin/env sh",
    'TARGET="$3"',
    'printf \'[{"file":"%s","line":2,"col":5,"code":"E1008","function":"main","message":"cannot assign to immutable binding","hint":"use var"}]\' "$TARGET"',
    "exit 1"
  ].join("\n");

  await fs.writeFile(fakeCompiler, script, { mode: 0o755 });
  try {
    const result = await checkDocumentContentWithFermix1(
      fakeCompiler,
      "/workspace/app/main.fmx",
      "fn main() -> i32 {\n    let x: i32 = 1;\n    x = 2;\n    return x;\n}\n",
      true
    );
    assert.equal(result.spawnErrorCode, undefined);
    assert.equal(result.parseError, undefined);
    assert.equal(result.exitCode, 1);
    assert.equal(result.diagnostics.length, 1);
    assert.equal(result.diagnostics[0].file, "/workspace/app/main.fmx");
    assert.equal(result.diagnostics[0].code, "E1008");
    assert.equal(result.diagnostics[0].hint, "use var");
  } finally {
    await fs.rm(tmpDir, { recursive: true, force: true });
  }
});
