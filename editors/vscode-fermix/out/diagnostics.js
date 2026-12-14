"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.buildCheckArgs = buildCheckArgs;
exports.parseFermixJsonDiagnostics = parseFermixJsonDiagnostics;
exports.formatDiagnosticMessage = formatDiagnosticMessage;
exports.runFermix1Check = runFermix1Check;
exports.checkDocumentContentWithFermix1 = checkDocumentContentWithFermix1;
const child_process_1 = require("child_process");
const crypto = __importStar(require("crypto"));
const fs = __importStar(require("fs/promises"));
const os = __importStar(require("os"));
const path = __importStar(require("path"));
function buildCheckArgs(filePath) {
    return ["check", "--format=json", filePath];
}
function toPositiveInt(value, fallback) {
    if (typeof value === "number" && Number.isFinite(value)) {
        const rounded = Math.trunc(value);
        return rounded >= 1 ? rounded : fallback;
    }
    if (typeof value === "string" && value.trim().length > 0) {
        const parsed = Number.parseInt(value.trim(), 10);
        if (Number.isFinite(parsed) && parsed >= 1) {
            return parsed;
        }
    }
    return fallback;
}
function normalizeSeverity(value) {
    if (typeof value !== "string") {
        return "error";
    }
    switch (value.trim().toLowerCase()) {
        case "warn":
        case "warning":
            return "warning";
        case "info":
        case "information":
            return "information";
        case "hint":
            return "hint";
        default:
            return "error";
    }
}
function normalizeRecord(raw) {
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
        return null;
    }
    const obj = raw;
    const message = typeof obj.message === "string" ? obj.message.trim() : "";
    if (message.length === 0) {
        return null;
    }
    const file = typeof obj.file === "string" ? obj.file : "";
    const line = toPositiveInt(obj.line, 1);
    // Stage-1 fermix1 emits `"col"`, while some tooling/docs use `"column"`.
    const column = toPositiveInt(obj.col !== undefined ? obj.col : obj.column, 1);
    const code = typeof obj.code === "string" ? obj.code.trim() : "";
    const fnRaw = typeof obj.function === "string" ? obj.function.trim() : "";
    const hintRaw = typeof obj.hint === "string" ? obj.hint.trim() : "";
    return {
        file,
        line,
        column,
        code,
        functionName: fnRaw.length > 0 ? fnRaw : null,
        message,
        hint: hintRaw.length > 0 ? hintRaw : null,
        severity: normalizeSeverity(obj.severity)
    };
}
function extractDiagnosticsList(parsed) {
    if (Array.isArray(parsed)) {
        return parsed;
    }
    if (typeof parsed === "object" && parsed !== null) {
        const record = parsed;
        if (Array.isArray(record.diagnostics)) {
            return record.diagnostics;
        }
        if (typeof record.message === "string") {
            return [record];
        }
    }
    return null;
}
function tryJsonParse(text) {
    try {
        return { ok: true, value: JSON.parse(text) };
    }
    catch (err) {
        return {
            ok: false,
            error: err instanceof Error ? err.message : String(err)
        };
    }
}
function extractEmbeddedJsonArray(text) {
    // Scan `[` positions that look like the start of a JSON array (`[]` or `[{...`)
    // and pair them with candidate `]` positions from the end, avoiding log prefixes like `[debug]`.
    const openIndices = [];
    for (let i = 0; i < text.length; i++) {
        if (text[i] === "[") {
            const rest = text.slice(i + 1).trimStart();
            if (rest.startsWith("{") || rest.startsWith("]")) {
                openIndices.push(i);
            }
        }
    }
    const closeIndices = [];
    for (let i = text.length - 1; i >= 0; i--) {
        if (text[i] === "]") {
            closeIndices.push(i);
        }
    }
    for (const start of openIndices) {
        for (const end of closeIndices) {
            if (end <= start) {
                break;
            }
            const parsed = tryJsonParse(text.slice(start, end + 1));
            if (parsed.ok) {
                const list = extractDiagnosticsList(parsed.value);
                if (list !== null) {
                    return list;
                }
            }
        }
    }
    return null;
}
/**
 * Parses `fermix1 check --format=json` output into normalized diagnostics.
 * Resilient to empty output, non-JSON prefix/suffix noise, and malformed entries.
 */
function parseFermixJsonDiagnostics(rawOutput) {
    const trimmed = rawOutput.trim();
    if (trimmed.length === 0) {
        return { diagnostics: [] };
    }
    const direct = tryJsonParse(trimmed);
    if (direct.ok) {
        const list = extractDiagnosticsList(direct.value);
        if (list !== null) {
            const diagnostics = list
                .map(normalizeRecord)
                .filter((item) => item !== null);
            return { diagnostics };
        }
        return {
            diagnostics: [],
            parseError: "Expected a JSON array or diagnostic object from fermix1"
        };
    }
    // Fallback 1: extract an embedded JSON array when stdout contains prefix/suffix log lines.
    const embeddedList = extractEmbeddedJsonArray(trimmed);
    if (embeddedList !== null) {
        const diagnostics = embeddedList
            .map(normalizeRecord)
            .filter((item) => item !== null);
        return { diagnostics };
    }
    // Fallback 2: recover newline-delimited JSON diagnostic objects if emitted.
    const lineDiagnostics = [];
    for (const line of trimmed.split(/\r?\n/)) {
        const candidate = line.trim().replace(/,$/, "");
        if (!candidate.startsWith("{") || !candidate.endsWith("}")) {
            continue;
        }
        const parsedLine = tryJsonParse(candidate);
        if (parsedLine.ok) {
            const item = normalizeRecord(parsedLine.value);
            if (item !== null) {
                lineDiagnostics.push(item);
            }
        }
    }
    if (lineDiagnostics.length > 0) {
        return { diagnostics: lineDiagnostics };
    }
    return {
        diagnostics: [],
        parseError: direct.error
    };
}
/**
 * Formats a diagnostic message with its optional `hint:` line clearly attached.
 */
function formatDiagnosticMessage(diag) {
    if (diag.hint && diag.hint.length > 0) {
        return `${diag.message}\nhint: ${diag.hint}`;
    }
    return diag.message;
}
/**
 * Invokes `fermix1 check --format=json <filePath>` and parses its JSON diagnostics.
 */
function runFermix1Check(compilerPath, filePath, options = {}) {
    const args = buildCheckArgs(filePath);
    const timeoutMs = options.timeoutMs ?? 10_000;
    return new Promise((resolve) => {
        (0, child_process_1.execFile)(compilerPath, args, {
            cwd: options.cwd,
            timeout: timeoutMs,
            maxBuffer: 4 * 1024 * 1024,
            windowsHide: true
        }, (error, stdout, stderr) => {
            const stdoutStr = typeof stdout === "string" ? stdout : String(stdout ?? "");
            const stderrStr = typeof stderr === "string" ? stderr : String(stderr ?? "");
            let exitCode = 0;
            let spawnErrorCode;
            if (error) {
                const errWithCode = error;
                if (typeof errWithCode.code === "string") {
                    spawnErrorCode = errWithCode.code;
                    exitCode = null;
                }
                else if (typeof errWithCode.code === "number") {
                    exitCode = errWithCode.code;
                }
                else if (typeof errWithCode.status === "number") {
                    exitCode = errWithCode.status;
                }
                else {
                    exitCode = 1;
                }
            }
            if (spawnErrorCode) {
                resolve({
                    diagnostics: [],
                    exitCode,
                    stdout: stdoutStr,
                    stderr: stderrStr,
                    spawnErrorCode
                });
                return;
            }
            const parsed = parseFermixJsonDiagnostics(stdoutStr);
            resolve({
                diagnostics: parsed.diagnostics,
                exitCode,
                stdout: stdoutStr,
                stderr: stderrStr,
                parseError: parsed.parseError
            });
        });
    });
}
/**
 * Checks either a saved file directly or an unsaved/dirty editor buffer via a temporary `.fmx` file.
 */
async function checkDocumentContentWithFermix1(compilerPath, sourceFilePath, content, isDirty, options = {}) {
    if (!isDirty && sourceFilePath.length > 0) {
        return runFermix1Check(compilerPath, sourceFilePath, options);
    }
    const baseName = sourceFilePath.length > 0 ? path.basename(sourceFilePath, ".fmx") : "untitled";
    const safeBase = baseName.replace(/[^A-Za-z0-9_.-]/g, "_") || "untitled";
    const nonce = crypto.randomBytes(6).toString("hex");
    const tempPath = path.join(os.tmpdir(), `fermix-vscode-${safeBase}-${nonce}.fmx`);
    await fs.writeFile(tempPath, content, "utf8");
    try {
        const result = await runFermix1Check(compilerPath, tempPath, options);
        const remapped = result.diagnostics.map((diag) => diag.file === tempPath || path.resolve(diag.file) === path.resolve(tempPath)
            ? { ...diag, file: sourceFilePath }
            : diag);
        return {
            ...result,
            diagnostics: remapped
        };
    }
    finally {
        await fs.unlink(tempPath).catch(() => undefined);
    }
}
