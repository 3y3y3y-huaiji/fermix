import test from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.resolve(__dirname, "..");

function readJson(relPath) {
  const fullPath = path.join(EXT_ROOT, relPath);
  return JSON.parse(fs.readFileSync(fullPath, "utf8"));
}

function collectPatterns(node, out = []) {
  if (!node || typeof node !== "object") {
    return out;
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      collectPatterns(item, out);
    }
    return out;
  }
  if (typeof node.match === "string") {
    out.push({ kind: "match", name: node.name ?? "(captures)", regex: node.match });
  }
  if (typeof node.begin === "string") {
    out.push({ kind: "begin", name: node.name ?? "(begin)", regex: node.begin });
  }
  if (typeof node.end === "string") {
    out.push({ kind: "end", name: node.name ?? "(end)", regex: node.end });
  }
  for (const value of Object.values(node)) {
    if (value && typeof value === "object") {
      collectPatterns(value, out);
    }
  }
  return out;
}

function collectIncludes(node, out = []) {
  if (!node || typeof node !== "object") {
    return out;
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      collectIncludes(item, out);
    }
    return out;
  }
  if (typeof node.include === "string" && node.include.startsWith("#")) {
    out.push(node.include.slice(1));
  }
  for (const value of Object.values(node)) {
    if (value && typeof value === "object") {
      collectIncludes(value, out);
    }
  }
  return out;
}

test("extension JSON manifests are valid and zero-runtime-dependency", () => {
  const pkg = readJson("package.json");
  const langConfig = readJson("language-configuration.json");
  const grammar = readJson("syntaxes/fermix.tmLanguage.json");

  assert.equal(pkg.name, "fermix");
  assert.equal(pkg.main, "./out/extension.js");
  assert.equal(pkg.dependencies, undefined);
  assert.ok(pkg.contributes.configuration.properties["fermix.compilerPath"]);
  assert.ok(pkg.contributes.configuration.properties["fermix.useStage1Diagnostics"]);
  assert.ok(pkg.contributes.configuration.properties["fermix.lspPath"]);
  assert.ok(pkg.contributes.configuration.properties["fermix.enableLspFallback"]);

  assert.equal(langConfig.comments.lineComment, "//");
  assert.equal(grammar.scopeName, "source.fermix");
});

test("TextMate grammar regexes compile and all #include targets exist", () => {
  const grammar = readJson("syntaxes/fermix.tmLanguage.json");
  const patterns = collectPatterns(grammar);
  assert.ok(patterns.length > 20, "expected non-trivial grammar patterns");

  for (const entry of patterns) {
    assert.doesNotThrow(
      () => new RegExp(entry.regex),
      `invalid regex in ${entry.name} (${entry.kind}): ${entry.regex}`
    );
  }

  const repoKeys = new Set(Object.keys(grammar.repository));
  for (const target of collectIncludes(grammar)) {
    assert.ok(repoKeys.has(target), `missing repository target #${target}`);
  }
});

test("TextMate grammar covers all Fermix v0.2, bare-metal, and verification syntax", () => {
  const grammar = readJson("syntaxes/fermix.tmLanguage.json");
  const repo = grammar.repository;

  const findRule = (repoKey, scopeName) => {
    const rule = repo[repoKey].patterns.find((p) => p.name === scopeName);
    assert.ok(rule, `expected rule ${scopeName} in repository.${repoKey}`);
    return new RegExp(rule.match);
  };

  // Contracts: where, requires, ensures, invariant
  const contractRe = findRule("keywords", "keyword.control.contract.fermix");
  for (const kw of ["where", "requires", "ensures", "invariant"]) {
    assert.ok(contractRe.test(kw), `contract keyword not matched: ${kw}`);
  }

  // Control flow & concurrency / error / capability syntax
  const controlRe = findRule("keywords", "keyword.control.fermix");
  for (const kw of ["parallel", "using", "try", "catch", "fail", "loop"]) {
    assert.ok(controlRe.test(kw), `control keyword not matched: ${kw}`);
  }
  assert.ok(controlRe.test("using(Mem)"), "using(Mem) should match control keyword");

  // Storage & ownership modifiers
  const modifierRe = findRule("keywords", "storage.modifier.fermix");
  for (const kw of ["raw", "sink", "inout"]) {
    assert.ok(modifierRe.test(kw), `storage modifier not matched: ${kw}`);
  }
  assert.ok(modifierRe.test("raw(Mem)"), "raw(Mem) should match storage modifier");

  // Bounded loop: loop(max = N)
  const boundedLoopRule = repo["bounded-loop"].patterns[0];
  const boundedLoopRe = new RegExp(boundedLoopRule.match);
  const loopMatch = boundedLoopRe.exec("loop(max = 1024) {");
  assert.ok(loopMatch, "loop(max = 1024) should match bounded-loop rule");
  assert.equal(loopMatch[1], "loop");
  assert.equal(loopMatch[2], "max");
  assert.equal(loopMatch[3], "=");

  // Builtin bare-metal & verification attributes
  const builtinAttrRe = findRule("attributes", "entity.other.attribute-name.builtin.fermix");
  for (const attr of [
    "@bitfield",
    "@mmio",
    "@no_recursion",
    "@flatten",
    "@interrupt",
    "@naked"
  ]) {
    assert.ok(builtinAttrRe.test(attr), `builtin attribute not matched: ${attr}`);
  }

  // Saturating, wrapping, checked, layout, assembly, and slice intrinsics
  const intrinsicRe = findRule("attributes", "support.function.intrinsic.fermix");
  for (const intr of [
    "@sat_add",
    "@sat_sub",
    "@sat_mul",
    "@sat_clamp",
    "@wrap_add",
    "@wrap_sub",
    "@wrap_mul",
    "@checked_add",
    "@checked_sub",
    "@checked_mul",
    "@sizeof",
    "@alignof",
    "@offset_of",
    "@asm",
    "@global_asm",
    "@copy_slice",
    "@move_slice",
    "@fill_slice",
    "@bf_get"
  ]) {
    assert.ok(intrinsicRe.test(`${intr}(a, b)`), `intrinsic not matched: ${intr}`);
  }

  // Modern layout/visibility modifiers and capability names
  for (const kw of ["frozen", "export"]) {
    assert.ok(modifierRe.test(kw), `storage modifier not matched: ${kw}`);
  }
  const capabilityRe = findRule("capabilities", "support.type.capability.fermix");
  for (const cap of ["Mem", "Asm", "FFI", "IO", "Spawn", "Alloc"]) {
    assert.ok(capabilityRe.test(cap), `capability not matched: ${cap}`);
  }

  // Integer & pointer-width primitive types
  const primitiveRe = findRule("primitives", "storage.type.primitive.fermix");
  for (const ty of [
    "usize",
    "isize",
    "u8",
    "u16",
    "u32",
    "u64",
    "i8",
    "i16",
    "i32",
    "i64"
  ]) {
    assert.ok(primitiveRe.test(ty), `primitive type not matched: ${ty}`);
  }
});
