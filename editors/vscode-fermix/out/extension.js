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
exports.activate = activate;
exports.deactivate = deactivate;
const path = __importStar(require("path"));
const vscode = __importStar(require("vscode"));
const diagnostics_1 = require("./diagnostics");
const lspClient_1 = require("./lspClient");
const FERMIX_LANGUAGE_ID = "fermix";
function readConfig() {
    const cfg = vscode.workspace.getConfiguration("fermix");
    const debounceRaw = cfg.get("diagnosticsDebounceMs", 350);
    const lspArgsRaw = cfg.get("lspArgs", ["lsp"]);
    return {
        compilerPath: cfg.get("compilerPath", "fermix1").trim() || "fermix1",
        useStage1Diagnostics: cfg.get("useStage1Diagnostics", true),
        diagnosticsOnChange: cfg.get("diagnosticsOnChange", true),
        diagnosticsDebounceMs: Number.isFinite(debounceRaw) ? Math.max(50, Math.trunc(debounceRaw)) : 350,
        lspPath: cfg.get("lspPath", "fermix").trim() || "fermix",
        lspArgs: Array.isArray(lspArgsRaw) && lspArgsRaw.length > 0 ? lspArgsRaw : ["lsp"],
        enableLspFallback: cfg.get("enableLspFallback", true)
    };
}
function isFermixDocument(doc) {
    return doc.languageId === FERMIX_LANGUAGE_ID;
}
function mapSeverity(severity) {
    switch (severity) {
        case "warning":
            return vscode.DiagnosticSeverity.Warning;
        case "information":
            return vscode.DiagnosticSeverity.Information;
        case "hint":
            return vscode.DiagnosticSeverity.Hint;
        default:
            return vscode.DiagnosticSeverity.Error;
    }
}
function mapLspSeverity(severity) {
    switch (severity) {
        case 2:
            return vscode.DiagnosticSeverity.Warning;
        case 3:
            return vscode.DiagnosticSeverity.Information;
        case 4:
            return vscode.DiagnosticSeverity.Hint;
        default:
            return vscode.DiagnosticSeverity.Error;
    }
}
function computeRange(doc, lineOneBased, colOneBased) {
    const maxLine = Math.max(0, doc.lineCount - 1);
    const lineIndex = Math.min(Math.max(0, lineOneBased - 1), maxLine);
    const lineText = doc.lineAt(lineIndex).text;
    const startChar = Math.min(Math.max(0, colOneBased - 1), lineText.length);
    // Highlight the token starting at `startChar` when present for clearer squiggles.
    const tail = lineText.slice(startChar);
    const tokenMatch = /^([@A-Za-z_][A-Za-z0-9_]*|[0-9]+(?:\.[0-9]+)?|\S)/.exec(tail);
    const tokenLen = tokenMatch ? tokenMatch[1].length : 1;
    const endChar = Math.min(lineText.length, startChar + tokenLen);
    return new vscode.Range(new vscode.Position(lineIndex, startChar), new vscode.Position(lineIndex, Math.max(startChar, endChar)));
}
function toVsCodeDiagnostic(doc, item) {
    const range = computeRange(doc, item.line, item.column);
    const diag = new vscode.Diagnostic(range, (0, diagnostics_1.formatDiagnosticMessage)(item), mapSeverity(item.severity));
    diag.source = "fermix1";
    if (item.code.length > 0) {
        diag.code = item.code;
    }
    if (item.hint && item.hint.length > 0) {
        const hintLabel = item.functionName
            ? `hint (in \`${item.functionName}\`): ${item.hint}`
            : `hint: ${item.hint}`;
        diag.relatedInformation = [
            new vscode.DiagnosticRelatedInformation(new vscode.Location(doc.uri, range), hintLabel)
        ];
    }
    else if (item.functionName) {
        diag.relatedInformation = [
            new vscode.DiagnosticRelatedInformation(new vscode.Location(doc.uri, range), `in function \`${item.functionName}\``)
        ];
    }
    return diag;
}
function toVsCodeLspDiagnostic(item) {
    const range = new vscode.Range(new vscode.Position(item.range.start.line, item.range.start.character), new vscode.Position(item.range.end.line, item.range.end.character));
    const diag = new vscode.Diagnostic(range, item.message, mapLspSeverity(item.severity));
    diag.source = item.source || "fermix-lsp";
    if (item.code !== undefined) {
        diag.code = item.code;
    }
    return diag;
}
function resolveDocumentCwd(doc) {
    const folders = vscode.workspace.workspaceFolders;
    if (folders && folders.length > 0) {
        return folders[0].uri.fsPath;
    }
    if (!doc.isUntitled && doc.uri.scheme === "file") {
        return path.dirname(doc.uri.fsPath);
    }
    return undefined;
}
class FermixDiagnosticController {
    collection;
    output;
    config;
    lspClient = null;
    usingLspFallback = false;
    warnedMissingCompiler = false;
    debounceTimers = new Map();
    runSequence = new Map();
    constructor(collection, output) {
        this.collection = collection;
        this.output = output;
        this.config = readConfig();
        if (!this.config.useStage1Diagnostics) {
            this.startLspFallback("fermix.useStage1Diagnostics is disabled");
        }
    }
    reloadConfig() {
        this.config = readConfig();
        this.warnedMissingCompiler = false;
        this.stopLspFallback();
        this.collection.clear();
        if (!this.config.useStage1Diagnostics) {
            this.startLspFallback("fermix.useStage1Diagnostics is disabled");
        }
        for (const doc of vscode.workspace.textDocuments) {
            if (isFermixDocument(doc)) {
                this.onDocumentOpened(doc);
            }
        }
    }
    onDocumentOpened(doc) {
        if (!isFermixDocument(doc)) {
            return;
        }
        if (this.usingLspFallback && this.lspClient) {
            this.lspClient.didOpen(doc.uri.toString(), doc.languageId, doc.version, doc.getText());
            return;
        }
        void this.checkDocumentNow(doc);
    }
    onDocumentSaved(doc) {
        if (!isFermixDocument(doc)) {
            return;
        }
        this.clearDebounce(doc.uri.toString());
        if (this.usingLspFallback && this.lspClient) {
            this.lspClient.didSave(doc.uri.toString(), doc.getText());
            return;
        }
        void this.checkDocumentNow(doc);
    }
    onDocumentChanged(doc) {
        if (!isFermixDocument(doc)) {
            return;
        }
        if (this.usingLspFallback && this.lspClient) {
            this.lspClient.didChange(doc.uri.toString(), doc.version, doc.getText());
            return;
        }
        if (!this.config.diagnosticsOnChange) {
            return;
        }
        const key = doc.uri.toString();
        this.clearDebounce(key);
        const timer = setTimeout(() => {
            this.debounceTimers.delete(key);
            void this.checkDocumentNow(doc);
        }, this.config.diagnosticsDebounceMs);
        this.debounceTimers.set(key, timer);
    }
    onDocumentClosed(doc) {
        const key = doc.uri.toString();
        this.clearDebounce(key);
        this.runSequence.delete(key);
        this.collection.delete(doc.uri);
        if (this.usingLspFallback && this.lspClient) {
            this.lspClient.didClose(key);
        }
    }
    async checkDocumentNow(doc) {
        if (!isFermixDocument(doc)) {
            return;
        }
        if (this.usingLspFallback) {
            return;
        }
        const key = doc.uri.toString();
        const seq = (this.runSequence.get(key) ?? 0) + 1;
        this.runSequence.set(key, seq);
        const filePath = doc.uri.scheme === "file" ? doc.uri.fsPath : doc.fileName;
        const isDirty = doc.isDirty || doc.isUntitled || doc.uri.scheme !== "file";
        const result = await (0, diagnostics_1.checkDocumentContentWithFermix1)(this.config.compilerPath, filePath, doc.getText(), isDirty, { cwd: resolveDocumentCwd(doc) });
        // Drop stale results if a newer check has started for this document.
        if (this.runSequence.get(key) !== seq) {
            return;
        }
        if (result.spawnErrorCode === "ENOENT") {
            if (!this.warnedMissingCompiler) {
                this.warnedMissingCompiler = true;
                this.output.appendLine(`[fermix1] executable not found at "${this.config.compilerPath}".`);
            }
            if (this.config.enableLspFallback) {
                this.startLspFallback(`"${this.config.compilerPath}" was not found on PATH`);
            }
            return;
        }
        if (result.spawnErrorCode) {
            this.output.appendLine(`[fermix1] failed to run "${this.config.compilerPath}": ${result.spawnErrorCode}`);
            return;
        }
        if (result.parseError) {
            this.output.appendLine(`[fermix1] JSON diagnostic parse warning (${filePath}): ${result.parseError}`);
        }
        const diagnostics = result.diagnostics.map((item) => toVsCodeDiagnostic(doc, item));
        this.collection.set(doc.uri, diagnostics);
    }
    dispose() {
        for (const timer of this.debounceTimers.values()) {
            clearTimeout(timer);
        }
        this.debounceTimers.clear();
        this.stopLspFallback();
    }
    clearDebounce(key) {
        const existing = this.debounceTimers.get(key);
        if (existing) {
            clearTimeout(existing);
            this.debounceTimers.delete(key);
        }
    }
    startLspFallback(reason) {
        if (this.usingLspFallback) {
            return;
        }
        this.usingLspFallback = true;
        const folders = vscode.workspace.workspaceFolders;
        const cwd = folders && folders.length > 0 ? folders[0].uri.fsPath : undefined;
        const rootUri = folders && folders.length > 0 ? folders[0].uri.toString() : null;
        this.output.appendLine(`[fermix] switching to fallback LSP (${this.config.lspPath} ${this.config.lspArgs.join(" ")}): ${reason}`);
        const client = new lspClient_1.FermixLspClient(this.config.lspPath, this.config.lspArgs, cwd, {
            onDiagnostics: (uriString, lspDiagnostics) => {
                const uri = vscode.Uri.parse(uriString);
                this.collection.set(uri, lspDiagnostics.map(toVsCodeLspDiagnostic));
            },
            onLog: (msg) => this.output.appendLine(msg),
            onError: (err) => {
                this.output.appendLine(`[fermix lsp] error: ${err.message}`);
            }
        });
        if (client.start(rootUri)) {
            this.lspClient = client;
            for (const doc of vscode.workspace.textDocuments) {
                if (isFermixDocument(doc)) {
                    client.didOpen(doc.uri.toString(), doc.languageId, doc.version, doc.getText());
                }
            }
        }
    }
    stopLspFallback() {
        if (this.lspClient) {
            this.lspClient.dispose();
            this.lspClient = null;
        }
        this.usingLspFallback = false;
    }
}
function activate(context) {
    const collection = vscode.languages.createDiagnosticCollection("fermix");
    const output = vscode.window.createOutputChannel("Fermix");
    const controller = new FermixDiagnosticController(collection, output);
    context.subscriptions.push(collection, output, controller, vscode.workspace.onDidOpenTextDocument((doc) => controller.onDocumentOpened(doc)), vscode.workspace.onDidSaveTextDocument((doc) => controller.onDocumentSaved(doc)), vscode.workspace.onDidChangeTextDocument((event) => controller.onDocumentChanged(event.document)), vscode.workspace.onDidCloseTextDocument((doc) => controller.onDocumentClosed(doc)), vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("fermix")) {
            controller.reloadConfig();
        }
    }), vscode.commands.registerCommand("fermix.checkCurrentFile", () => {
        const editor = vscode.window.activeTextEditor;
        if (editor && isFermixDocument(editor.document)) {
            void controller.checkDocumentNow(editor.document);
        }
    }));
    for (const doc of vscode.workspace.textDocuments) {
        if (isFermixDocument(doc)) {
            controller.onDocumentOpened(doc);
        }
    }
}
function deactivate() {
    // All resources are cleaned up via context.subscriptions.
}
