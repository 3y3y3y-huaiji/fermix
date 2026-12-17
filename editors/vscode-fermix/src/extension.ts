import { spawn } from "child_process";
import * as path from "path";
import * as vscode from "vscode";
import {
  checkDocumentContentWithFermix1,
  DiagnosticSeverityName,
  FermixJsonDiagnostic,
  formatDiagnosticMessage
} from "./diagnostics";
import {
  FermixLspClient,
  LspCodeAction,
  LspCompletionItem,
  LspDiagnostic,
  LspDocumentSymbol,
  LspHover,
  LspLocation,
  LspPosition,
  LspRange
} from "./lspClient";

const FERMIX_LANGUAGE_ID = "fermix";

interface FermixExtensionConfig {
  compilerPath: string;
  useStage1Diagnostics: boolean;
  diagnosticsOnChange: boolean;
  diagnosticsDebounceMs: number;
  lspPath: string;
  lspArgs: string[];
  enableLsp: boolean;
  enableLspFallback: boolean;
  formatterPath: string;
  formatterArgs: string[];
}

function readConfig(): FermixExtensionConfig {
  const cfg = vscode.workspace.getConfiguration("fermix");
  const debounceRaw = cfg.get<number>("diagnosticsDebounceMs", 350);
  const lspArgsRaw = cfg.get<string[]>("lspArgs", []);
  const formatterArgsRaw = cfg.get<string[]>("formatterArgs", []);
  return {
    compilerPath: cfg.get<string>("compilerPath", "fermix").trim() || "fermix",
    useStage1Diagnostics: cfg.get<boolean>("useStage1Diagnostics", true),
    diagnosticsOnChange: cfg.get<boolean>("diagnosticsOnChange", true),
    diagnosticsDebounceMs: Number.isFinite(debounceRaw) ? Math.max(50, Math.trunc(debounceRaw)) : 350,
    lspPath: cfg.get<string>("lspPath", "fermix-lsp").trim() || "fermix-lsp",
    lspArgs: Array.isArray(lspArgsRaw) ? lspArgsRaw : [],
    enableLsp: cfg.get<boolean>("enableLsp", true),
    enableLspFallback: cfg.get<boolean>("enableLspFallback", true),
    formatterPath: cfg.get<string>("formatterPath", "fermix-fmt").trim() || "fermix-fmt",
    formatterArgs: Array.isArray(formatterArgsRaw) ? formatterArgsRaw : []
  };
}

function isFermixDocument(doc: vscode.TextDocument): boolean {
  return doc.languageId === FERMIX_LANGUAGE_ID;
}

function mapSeverity(severity: DiagnosticSeverityName): vscode.DiagnosticSeverity {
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

function mapLspSeverity(severity: number | undefined): vscode.DiagnosticSeverity {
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

function toVsCodeRange(range: LspRange): vscode.Range {
  return new vscode.Range(
    new vscode.Position(range.start.line, range.start.character),
    new vscode.Position(range.end.line, range.end.character)
  );
}

function toLspPosition(position: vscode.Position): LspPosition {
  return { line: position.line, character: position.character };
}

function toLspRange(range: vscode.Range): LspRange {
  return {
    start: toLspPosition(range.start),
    end: toLspPosition(range.end)
  };
}

function mapLspCompletionKind(kind: number | undefined): vscode.CompletionItemKind {
  switch (kind) {
    case 2:
      return vscode.CompletionItemKind.Method;
    case 3:
      return vscode.CompletionItemKind.Function;
    case 4:
      return vscode.CompletionItemKind.Constructor;
    case 5:
      return vscode.CompletionItemKind.Field;
    case 6:
      return vscode.CompletionItemKind.Variable;
    case 7:
      return vscode.CompletionItemKind.Class;
    case 8:
      return vscode.CompletionItemKind.Interface;
    case 9:
      return vscode.CompletionItemKind.Module;
    case 10:
      return vscode.CompletionItemKind.Property;
    case 14:
      return vscode.CompletionItemKind.Keyword;
    case 15:
      return vscode.CompletionItemKind.Snippet;
    default:
      return vscode.CompletionItemKind.Text;
  }
}

function mapLspSymbolKind(kind: number | undefined): vscode.SymbolKind {
  switch (kind) {
    case 1:
      return vscode.SymbolKind.File;
    case 2:
      return vscode.SymbolKind.Module;
    case 3:
      return vscode.SymbolKind.Namespace;
    case 4:
      return vscode.SymbolKind.Package;
    case 5:
      return vscode.SymbolKind.Class;
    case 6:
      return vscode.SymbolKind.Method;
    case 7:
      return vscode.SymbolKind.Property;
    case 8:
      return vscode.SymbolKind.Field;
    case 9:
      return vscode.SymbolKind.Constructor;
    case 10:
      return vscode.SymbolKind.Enum;
    case 11:
      return vscode.SymbolKind.Interface;
    case 12:
      return vscode.SymbolKind.Function;
    case 13:
      return vscode.SymbolKind.Variable;
    case 14:
      return vscode.SymbolKind.Constant;
    case 22:
      return vscode.SymbolKind.EnumMember;
    case 23:
      return vscode.SymbolKind.Struct;
    case 24:
      return vscode.SymbolKind.Event;
    case 25:
      return vscode.SymbolKind.Operator;
    case 26:
      return vscode.SymbolKind.TypeParameter;
    default:
      return vscode.SymbolKind.Variable;
  }
}

function toVsCodeDocumentSymbol(symbol: LspDocumentSymbol): vscode.DocumentSymbol {
  const range = toVsCodeRange(symbol.range);
  const selectionRange = toVsCodeRange(symbol.selectionRange || symbol.range);
  const converted = new vscode.DocumentSymbol(
    symbol.name,
    symbol.detail ?? "",
    mapLspSymbolKind(symbol.kind),
    range,
    selectionRange
  );
  if (symbol.children && symbol.children.length > 0) {
    converted.children = symbol.children.map(toVsCodeDocumentSymbol);
  }
  return converted;
}

function computeRange(doc: vscode.TextDocument, lineOneBased: number, colOneBased: number): vscode.Range {
  const maxLine = Math.max(0, doc.lineCount - 1);
  const lineIndex = Math.min(Math.max(0, lineOneBased - 1), maxLine);
  const lineText = doc.lineAt(lineIndex).text;
  const startChar = Math.min(Math.max(0, colOneBased - 1), lineText.length);

  // Highlight the token starting at `startChar` when present for clearer squiggles.
  const tail = lineText.slice(startChar);
  const tokenMatch = /^([@A-Za-z_][A-Za-z0-9_]*|[0-9]+(?:\.[0-9]+)?|\S)/.exec(tail);
  const tokenLen = tokenMatch ? tokenMatch[1].length : 1;
  const endChar = Math.min(lineText.length, startChar + tokenLen);

  return new vscode.Range(
    new vscode.Position(lineIndex, startChar),
    new vscode.Position(lineIndex, Math.max(startChar, endChar))
  );
}

function toVsCodeDiagnostic(doc: vscode.TextDocument, item: FermixJsonDiagnostic): vscode.Diagnostic {
  const range = computeRange(doc, item.line, item.column);
  const diag = new vscode.Diagnostic(range, formatDiagnosticMessage(item), mapSeverity(item.severity));
  diag.source = "fermix";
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
  } else if (item.functionName) {
    diag.relatedInformation = [
      new vscode.DiagnosticRelatedInformation(
        new vscode.Location(doc.uri, range),
        `in function \`${item.functionName}\``
      )
    ];
  }

  return diag;
}

function toVsCodeLspDiagnostic(item: LspDiagnostic): vscode.Diagnostic {
  const range = toVsCodeRange(item.range);
  const diag = new vscode.Diagnostic(range, item.message, mapLspSeverity(item.severity));
  diag.source = item.source || "fermix-lsp";
  if (item.code !== undefined) {
    diag.code = item.code;
  }
  return diag;
}

function resolveDocumentCwd(doc: vscode.TextDocument): string | undefined {
  const folders = vscode.workspace.workspaceFolders;
  if (folders && folders.length > 0) {
    return folders[0].uri.fsPath;
  }
  if (!doc.isUntitled && doc.uri.scheme === "file") {
    return path.dirname(doc.uri.fsPath);
  }
  return undefined;
}

function resolveWorkspaceCwd(): string | undefined {
  const folders = vscode.workspace.workspaceFolders;
  if (folders && folders.length > 0) {
    return folders[0].uri.fsPath;
  }
  return undefined;
}

interface FormatterRunResult {
  ok: boolean;
  output: string;
  error?: string;
}

function runFermixFmt(
  command: string,
  args: string[],
  content: string,
  cwd: string | undefined
): Promise<FormatterRunResult> {
  return new Promise((resolve) => {
    let stdout = "";
    let stderr = "";
    let settled = false;

    const finish = (result: FormatterRunResult): void => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(result);
      }
    };

    const child = spawn(command, args, {
      cwd,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true
    });

    const timer = setTimeout(() => {
      try {
        child.kill();
      } catch {
        // Ignore kill errors.
      }
      finish({ ok: false, output: "", error: "fermix-fmt timed out" });
    }, 10_000);

    child.stdout.on("data", (chunk: Buffer) => {
      stdout += chunk.toString("utf8");
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr += chunk.toString("utf8");
    });
    child.on("error", (err: Error) => {
      finish({ ok: false, output: "", error: err.message });
    });
    child.on("close", (code) => {
      if (code === 0) {
        finish({ ok: true, output: stdout });
      } else {
        finish({
          ok: false,
          output: stdout,
          error: stderr.trim() || `fermix-fmt exited with code ${String(code)}`
        });
      }
    });

    child.stdin.end(content, "utf8");
  });
}

class FermixService implements vscode.Disposable {
  private readonly collection: vscode.DiagnosticCollection;
  private readonly output: vscode.OutputChannel;
  private config: FermixExtensionConfig;
  private lspClient: FermixLspClient | null = null;
  private usingLspDiagnostics = false;
  private warnedMissingCompiler = false;
  private readonly debounceTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private readonly runSequence = new Map<string, number>();
  private readonly lspOpenedUris = new Set<string>();

  constructor(collection: vscode.DiagnosticCollection, output: vscode.OutputChannel) {
    this.collection = collection;
    this.output = output;
    this.config = readConfig();
    this.usingLspDiagnostics = !this.config.useStage1Diagnostics;
    this.ensureLspStarted("extension activation");
  }

  public reloadConfig(): void {
    this.config = readConfig();
    this.warnedMissingCompiler = false;
    this.usingLspDiagnostics = !this.config.useStage1Diagnostics;
    this.clearAllDebounces();
    this.collection.clear();
    this.stopLsp();
    this.ensureLspStarted("configuration reloaded");
    for (const doc of vscode.workspace.textDocuments) {
      if (isFermixDocument(doc)) {
        this.onDocumentOpened(doc);
      }
    }
  }

  public onDocumentOpened(doc: vscode.TextDocument): void {
    if (!isFermixDocument(doc)) {
      return;
    }
    if (this.config.enableLsp) {
      if (!this.lspClient) {
        this.ensureLspStarted("document opened");
      }
      const key = doc.uri.toString();
      if (this.lspClient && !this.lspOpenedUris.has(key)) {
        this.lspClient.didOpen(key, doc.languageId, doc.version, doc.getText());
        this.lspOpenedUris.add(key);
      }
    }
    if (!this.usingLspDiagnostics) {
      void this.checkDocumentNow(doc);
    }
  }

  public onDocumentSaved(doc: vscode.TextDocument): void {
    if (!isFermixDocument(doc)) {
      return;
    }
    this.clearDebounce(doc.uri.toString());
    if (this.lspClient) {
      this.lspClient.didSave(doc.uri.toString(), doc.getText());
    }
    if (!this.usingLspDiagnostics) {
      void this.checkDocumentNow(doc);
    }
  }

  public onDocumentChanged(doc: vscode.TextDocument): void {
    if (!isFermixDocument(doc)) {
      return;
    }
    if (this.lspClient && this.config.enableLsp) {
      const key = doc.uri.toString();
      if (!this.lspOpenedUris.has(key)) {
        this.lspClient.didOpen(key, doc.languageId, doc.version, doc.getText());
        this.lspOpenedUris.add(key);
      } else {
        this.lspClient.didChange(key, doc.version, doc.getText());
      }
    }
    if (this.usingLspDiagnostics) {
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

  public onDocumentClosed(doc: vscode.TextDocument): void {
    const key = doc.uri.toString();
    this.clearDebounce(key);
    this.runSequence.delete(key);
    this.collection.delete(doc.uri);
    if (this.lspClient) {
      this.lspClient.didClose(key);
    }
    this.lspOpenedUris.delete(key);
  }

  public async checkDocumentNow(doc: vscode.TextDocument): Promise<void> {
    if (!isFermixDocument(doc) || this.usingLspDiagnostics) {
      return;
    }

    const key = doc.uri.toString();
    const seq = (this.runSequence.get(key) ?? 0) + 1;
    this.runSequence.set(key, seq);

    const filePath = doc.uri.scheme === "file" ? doc.uri.fsPath : doc.fileName;
    const isDirty = doc.isDirty || doc.isUntitled || doc.uri.scheme !== "file";
    const result = await checkDocumentContentWithFermix1(
      this.config.compilerPath,
      filePath,
      doc.getText(),
      isDirty,
      { cwd: resolveDocumentCwd(doc) }
    );

    if (this.runSequence.get(key) !== seq) {
      return;
    }

    if (result.spawnErrorCode === "ENOENT") {
      if (!this.warnedMissingCompiler) {
        this.warnedMissingCompiler = true;
        this.output.appendLine(
          `[fermix] executable not found at "${this.config.compilerPath}".`
        );
      }
      if (this.config.enableLspFallback && this.config.enableLsp) {
        this.startLspDiagnosticsFallback(`"${this.config.compilerPath}" was not found on PATH`);
      }
      return;
    }

    if (result.spawnErrorCode) {
      this.output.appendLine(
        `[fermix] failed to run "${this.config.compilerPath}": ${result.spawnErrorCode}`
      );
      return;
    }

    if (result.parseError) {
      this.output.appendLine(
        `[fermix] JSON diagnostic parse warning (${filePath}): ${result.parseError}`
      );
    }

    const diagnostics = result.diagnostics.map((item) => toVsCodeDiagnostic(doc, item));
    this.collection.set(doc.uri, diagnostics);
  }

  public async provideDefinition(
    document: vscode.TextDocument,
    position: vscode.Position
  ): Promise<vscode.Location | null> {
    const result = await this.lspRequest<LspLocation | LspLocation[] | null>("textDocument/definition", {
      textDocument: { uri: document.uri.toString() },
      position: { line: position.line, character: position.character }
    });
    if (!result) {
      return null;
    }
    const loc = Array.isArray(result) ? result[0] : result;
    if (!loc) {
      return null;
    }
    return new vscode.Location(vscode.Uri.parse(loc.uri), toVsCodeRange(loc.range));
  }

  public async provideHover(
    document: vscode.TextDocument,
    position: vscode.Position
  ): Promise<vscode.Hover | null> {
    const result = await this.lspRequest<LspHover | null>("textDocument/hover", {
      textDocument: { uri: document.uri.toString() },
      position: { line: position.line, character: position.character }
    });
    if (!result) {
      return null;
    }
    const contents = result.contents;
    let value = "";
    if (typeof contents === "string") {
      value = contents;
    } else if (contents && typeof contents.value === "string") {
      value = contents.value;
    }
    if (value.length === 0) {
      return null;
    }
    return new vscode.Hover(value, result.range ? toVsCodeRange(result.range) : undefined);
  }

  public async provideCompletionItems(
    document: vscode.TextDocument,
    position: vscode.Position
  ): Promise<vscode.CompletionItem[]> {
    const result = await this.lspRequest<LspCompletionItem[] | { items?: LspCompletionItem[] } | null>(
      "textDocument/completion",
      {
        textDocument: { uri: document.uri.toString() },
        position: { line: position.line, character: position.character }
      }
    );
    if (!result) {
      return [];
    }
    const rawItems = Array.isArray(result) ? result : result.items ?? [];
    return rawItems.map((entry) => {
      const item = new vscode.CompletionItem(
        entry.label,
        mapLspCompletionKind(entry.kind)
      );
      if (entry.detail !== undefined) {
        item.detail = entry.detail;
      }
      if (entry.documentation !== undefined) {
        if (typeof entry.documentation === "string") {
          item.documentation = entry.documentation;
        } else if (entry.documentation && typeof entry.documentation.value === "string") {
          item.documentation = entry.documentation.value;
        }
      }
      if (entry.insertTextFormat === 2) {
        item.insertText = new vscode.SnippetString(entry.insertText ?? entry.label);
      } else if (entry.insertText !== undefined) {
        item.insertText = entry.insertText;
      }
      if (entry.sortText !== undefined) {
        item.sortText = entry.sortText;
      }
      return item;
    });
  }

  public async provideDocumentSymbols(
    document: vscode.TextDocument
  ): Promise<vscode.DocumentSymbol[]> {
    if (!isFermixDocument(document)) {
      return [];
    }
    const result = await this.lspRequest<LspDocumentSymbol[] | null>("textDocument/documentSymbol", {
      textDocument: { uri: document.uri.toString() }
    });
    if (!Array.isArray(result)) {
      return [];
    }
    return result.map(toVsCodeDocumentSymbol);
  }

  public async provideCodeActions(
    document: vscode.TextDocument,
    range: vscode.Range,
    context: vscode.CodeActionContext
  ): Promise<vscode.CodeAction[]> {
    if (!isFermixDocument(document)) {
      return [];
    }
    const diagnostics = context.diagnostics.map((diag) => ({
      range: toLspRange(diag.range),
      severity: diag.severity,
      code: diag.code,
      source: diag.source,
      message: diag.message
    }));
    const result = await this.lspRequest<LspCodeAction[] | null>("textDocument/codeAction", {
      textDocument: { uri: document.uri.toString() },
      range: toLspRange(range),
      context: { diagnostics }
    });
    if (!Array.isArray(result)) {
      return [];
    }
    return result.map((entry) => {
      const kind =
        entry.kind === "quickfix" ? vscode.CodeActionKind.QuickFix : undefined;
      const action = new vscode.CodeAction(entry.title, kind);
      if (entry.isPreferred !== undefined) {
        action.isPreferred = entry.isPreferred;
      }
      if (entry.edit && entry.edit.changes) {
        const workspaceEdit = new vscode.WorkspaceEdit();
        for (const [uriString, edits] of Object.entries(entry.edit.changes)) {
          const uri = vscode.Uri.parse(uriString);
          for (const textEdit of edits) {
            workspaceEdit.replace(uri, toVsCodeRange(textEdit.range), textEdit.newText);
          }
        }
        action.edit = workspaceEdit;
      }
      return action;
    });
  }

  public async provideFormattingEdits(document: vscode.TextDocument): Promise<vscode.TextEdit[]> {
    if (!isFermixDocument(document)) {
      return [];
    }
    const source = document.getText();
    const result = await runFermixFmt(
      this.config.formatterPath,
      this.config.formatterArgs,
      source,
      resolveDocumentCwd(document)
    );
    if (!result.ok) {
      this.output.appendLine(
        `[fermix-fmt] ${result.error ?? "formatting failed"}`
      );
      return [];
    }
    if (result.output === source) {
      return [];
    }
    const lastLine = document.lineAt(Math.max(0, document.lineCount - 1));
    const fullRange = new vscode.Range(
      new vscode.Position(0, 0),
      lastLine.range.end
    );
    return [new vscode.TextEdit(fullRange, result.output)];
  }

  public restartLanguageServer(): void {
    this.stopLsp();
    this.lspOpenedUris.clear();
    this.ensureLspStarted("manual restart");
    for (const doc of vscode.workspace.textDocuments) {
      if (isFermixDocument(doc)) {
        const key = doc.uri.toString();
        if (this.lspClient) {
          this.lspClient.didOpen(key, doc.languageId, doc.version, doc.getText());
          this.lspOpenedUris.add(key);
        }
      }
    }
  }

  public dispose(): void {
    this.clearAllDebounces();
    this.stopLsp();
  }

  private clearDebounce(key: string): void {
    const existing = this.debounceTimers.get(key);
    if (existing) {
      clearTimeout(existing);
      this.debounceTimers.delete(key);
    }
  }

  private clearAllDebounces(): void {
    for (const timer of this.debounceTimers.values()) {
      clearTimeout(timer);
    }
    this.debounceTimers.clear();
  }

  private ensureLspStarted(reason: string): FermixLspClient | null {
    if (!this.config.enableLsp || this.lspClient) {
      return this.lspClient;
    }
    const folders = vscode.workspace.workspaceFolders;
    const cwd = resolveWorkspaceCwd();
    const rootUri = folders && folders.length > 0 ? folders[0].uri.toString() : null;
    this.output.appendLine(
      `[fermix] starting language server (${reason}): ${this.config.lspPath} ${this.config.lspArgs.join(" ")}`
    );

    const client = new FermixLspClient(
      this.config.lspPath,
      this.config.lspArgs,
      cwd,
      {
        onDiagnostics: (uriString, lspDiagnostics) => {
          if (!this.usingLspDiagnostics) {
            return;
          }
          const uri = vscode.Uri.parse(uriString);
          this.collection.set(uri, lspDiagnostics.map(toVsCodeLspDiagnostic));
        },
        onLog: (msg) => this.output.appendLine(msg),
        onError: (err) => {
          this.output.appendLine(`[fermix lsp] error: ${err.message}`);
        }
      }
    );

    if (client.start(rootUri)) {
      this.lspClient = client;
    }
    return this.lspClient;
  }

  private stopLsp(): void {
    if (this.lspClient) {
      this.lspClient.dispose();
      this.lspClient = null;
    }
    this.lspOpenedUris.clear();
  }

  private startLspDiagnosticsFallback(reason: string): void {
    if (this.usingLspDiagnostics) {
      return;
    }
    this.usingLspDiagnostics = true;
    this.output.appendLine(`[fermix] switching diagnostics to LSP: ${reason}`);
    const client = this.lspClient ?? this.ensureLspStarted("diagnostics fallback");
    if (client) {
      for (const doc of vscode.workspace.textDocuments) {
        if (isFermixDocument(doc)) {
          const key = doc.uri.toString();
          if (!this.lspOpenedUris.has(key)) {
            client.didOpen(key, doc.languageId, doc.version, doc.getText());
            this.lspOpenedUris.add(key);
          } else {
            // Re-send document content to trigger an immediate diagnostic refresh.
            client.didChange(key, doc.version, doc.getText());
          }
        }
      }
    }
  }

  private async lspRequest<T>(method: string, params: unknown): Promise<T | null> {
    if (!this.config.enableLsp) {
      return null;
    }
    if (!this.lspClient) {
      this.ensureLspStarted("language feature request");
    }
    if (!this.lspClient) {
      return null;
    }
    try {
      return await this.lspClient.request<T>(method, params);
    } catch (err) {
      this.output.appendLine(
        `[fermix lsp] ${method} failed: ${err instanceof Error ? err.message : String(err)}`
      );
      return null;
    }
  }
}

export function activate(context: vscode.ExtensionContext): void {
  const collection = vscode.languages.createDiagnosticCollection("fermix");
  const output = vscode.window.createOutputChannel("Fermix");
  const service = new FermixService(collection, output);

  const selector: vscode.DocumentSelector = { language: FERMIX_LANGUAGE_ID };

  context.subscriptions.push(
    collection,
    output,
    service,
    vscode.languages.registerDefinitionProvider(selector, {
      provideDefinition: (document, position) => service.provideDefinition(document, position)
    }),
    vscode.languages.registerHoverProvider(selector, {
      provideHover: (document, position) => service.provideHover(document, position)
    }),
    vscode.languages.registerCompletionItemProvider(
      selector,
      {
        provideCompletionItems: (document, position) =>
          service.provideCompletionItems(document, position)
      },
      "."
    ),
    vscode.languages.registerDocumentFormattingEditProvider(selector, {
      provideDocumentFormattingEdits: (document) => service.provideFormattingEdits(document)
    }),
    vscode.languages.registerDocumentSymbolProvider(selector, {
      provideDocumentSymbols: (document) => service.provideDocumentSymbols(document)
    }),
    vscode.languages.registerCodeActionProvider(selector, {
      provideCodeActions: (document, range, context) =>
        service.provideCodeActions(document, range, context)
    }),
    vscode.workspace.onDidOpenTextDocument((doc) => service.onDocumentOpened(doc)),
    vscode.workspace.onDidSaveTextDocument((doc) => service.onDocumentSaved(doc)),
    vscode.workspace.onDidChangeTextDocument((event) => service.onDocumentChanged(event.document)),
    vscode.workspace.onDidCloseTextDocument((doc) => service.onDocumentClosed(doc)),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration("fermix")) {
        service.reloadConfig();
      }
    }),
    vscode.commands.registerCommand("fermix.checkCurrentFile", () => {
      const editor = vscode.window.activeTextEditor;
      if (editor && isFermixDocument(editor.document)) {
        void service.checkDocumentNow(editor.document);
      }
    }),
    vscode.commands.registerCommand("fermix.formatDocument", async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor || !isFermixDocument(editor.document)) {
        return;
      }
      await vscode.commands.executeCommand("editor.action.formatDocument");
    }),
    vscode.commands.registerCommand("fermix.restartLanguageServer", () => {
      service.restartLanguageServer();
    })
  );

  for (const doc of vscode.workspace.textDocuments) {
    if (isFermixDocument(doc)) {
      service.onDocumentOpened(doc);
    }
  }
}

export function deactivate(): void {
  // All resources are cleaned up via context.subscriptions.
}
