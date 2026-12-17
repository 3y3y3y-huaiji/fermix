import { ChildProcessWithoutNullStreams, spawn } from "child_process";

export interface LspPosition {
  line: number;
  character: number;
}

export interface LspRange {
  start: LspPosition;
  end: LspPosition;
}

export interface LspDiagnostic {
  range: LspRange;
  severity?: number;
  code?: string | number;
  source?: string;
  message: string;
}

export interface LspLocation {
  uri: string;
  range: LspRange;
}

export interface LspHover {
  contents: { kind?: string; value?: string } | string;
  range?: LspRange;
}

export interface LspCompletionItem {
  label: string;
  kind?: number;
  detail?: string;
  documentation?: { kind?: string; value?: string } | string;
  insertText?: string;
  insertTextFormat?: number;
  sortText?: string;
}

export interface LspDocumentSymbol {
  name: string;
  detail?: string;
  kind: number;
  range: LspRange;
  selectionRange: LspRange;
  children?: LspDocumentSymbol[];
}

export interface LspTextEdit {
  range: LspRange;
  newText: string;
}

export interface LspWorkspaceEdit {
  changes?: Record<string, LspTextEdit[]>;
}

export interface LspCodeAction {
  title: string;
  kind?: string;
  diagnostics?: LspDiagnostic[];
  edit?: LspWorkspaceEdit;
  isPreferred?: boolean;
}

export interface LspClientCallbacks {
  onDiagnostics: (uri: string, diagnostics: LspDiagnostic[]) => void;
  onLog?: (message: string) => void;
  onError?: (error: Error) => void;
}

interface JsonRpcMessage {
  jsonrpc: "2.0";
  id?: number | string;
  method?: string;
  params?: unknown;
  result?: unknown;
  error?: { code: number; message: string };
}

interface PendingRequest {
  resolve: (value: unknown) => void;
  reject: (reason: Error) => void;
}

/**
 * Minimal zero-dependency JSON-RPC 2.0 stdio client for the standalone
 * `fermix-lsp` server (and legacy `fermix lsp` fallback).
 */
export class FermixLspClient {
  private readonly command: string;
  private readonly args: string[];
  private readonly cwd: string | undefined;
  private readonly callbacks: LspClientCallbacks;
  private proc: ChildProcessWithoutNullStreams | null = null;
  private buffer: Buffer = Buffer.alloc(0);
  private nextId = 1;
  private initId: number | null = null;
  private initialized = false;
  private pendingMessages: JsonRpcMessage[] = [];
  private readonly pendingRequests = new Map<number, PendingRequest>();
  private disposed = false;

  constructor(
    command: string,
    args: string[],
    cwd: string | undefined,
    callbacks: LspClientCallbacks
  ) {
    this.command = command;
    this.args = args;
    this.cwd = cwd;
    this.callbacks = callbacks;
  }

  public start(rootUri: string | null): boolean {
    if (this.proc || this.disposed) {
      return this.proc !== null;
    }

    try {
      this.proc = spawn(this.command, this.args, {
        cwd: this.cwd,
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true
      });
    } catch (err) {
      this.callbacks.onError?.(err instanceof Error ? err : new Error(String(err)));
      return false;
    }

    this.proc.stdout.on("data", (chunk: Buffer) => {
      this.buffer = Buffer.concat([this.buffer, chunk]);
      this.drainBuffer();
    });

    this.proc.stderr.on("data", (chunk: Buffer) => {
      const text = chunk.toString("utf8").trim();
      if (text.length > 0) {
        this.callbacks.onLog?.(`[fermix lsp stderr] ${text}`);
      }
    });

    this.proc.on("error", (err: Error) => {
      this.callbacks.onError?.(err);
      this.rejectAllPending(err);
      this.proc = null;
      this.initialized = false;
    });

    this.proc.on("exit", (code, signal) => {
      this.callbacks.onLog?.(
        `[fermix lsp] exited (code=${String(code)}, signal=${String(signal)})`
      );
      this.rejectAllPending(new Error("fermix-lsp exited"));
      this.proc = null;
      this.initialized = false;
    });

    const initId = this.nextId++;
    this.initId = initId;
    this.sendRaw({
      jsonrpc: "2.0",
      id: initId,
      method: "initialize",
      params: {
        processId: process.pid,
        rootUri,
        capabilities: {
          textDocument: {
            publishDiagnostics: {},
            definition: {},
            hover: {},
            completion: {
              completionItem: {
                snippetSupport: true,
                documentationFormat: ["markdown", "plaintext"]
              }
            },
            documentSymbol: {},
            codeAction: {
              codeActionLiteralSupport: {
                codeActionKind: { valueSet: ["quickfix"] }
              }
            }
          }
        }
      }
    });

    return true;
  }

  public request<T = unknown>(method: string, params: unknown): Promise<T> {
    if (this.disposed || !this.proc) {
      return Promise.reject(new Error("fermix-lsp client is not running"));
    }
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pendingRequests.set(id, {
        resolve: (value) => resolve(value as T),
        reject
      });
      this.sendOrQueue({ jsonrpc: "2.0", id, method, params });
    });
  }

  public didOpen(uri: string, languageId: string, version: number, text: string): void {
    this.sendOrQueue({
      jsonrpc: "2.0",
      method: "textDocument/didOpen",
      params: {
        textDocument: { uri, languageId, version, text }
      }
    });
  }

  public didChange(uri: string, version: number, text: string): void {
    this.sendOrQueue({
      jsonrpc: "2.0",
      method: "textDocument/didChange",
      params: {
        textDocument: { uri, version },
        contentChanges: [{ text }]
      }
    });
  }

  public didSave(uri: string, text: string): void {
    this.sendOrQueue({
      jsonrpc: "2.0",
      method: "textDocument/didSave",
      params: {
        textDocument: { uri },
        text
      }
    });
  }

  public didClose(uri: string): void {
    this.sendOrQueue({
      jsonrpc: "2.0",
      method: "textDocument/didClose",
      params: {
        textDocument: { uri }
      }
    });
  }

  public dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.rejectAllPending(new Error("fermix-lsp client disposed"));
    if (this.proc) {
      try {
        this.sendRaw({ jsonrpc: "2.0", id: this.nextId++, method: "shutdown", params: null });
        this.sendRaw({ jsonrpc: "2.0", method: "exit", params: null });
      } catch {
        // Ignore write errors during shutdown.
      }
      this.proc.kill();
      this.proc = null;
    }
    this.initialized = false;
    this.pendingMessages = [];
  }

  private rejectAllPending(error: Error): void {
    for (const pending of this.pendingRequests.values()) {
      pending.reject(error);
    }
    this.pendingRequests.clear();
  }

  private sendOrQueue(message: JsonRpcMessage): void {
    if (!this.initialized) {
      this.pendingMessages.push(message);
      return;
    }
    this.sendRaw(message);
  }

  private sendRaw(message: JsonRpcMessage): void {
    if (!this.proc || !this.proc.stdin.writable) {
      return;
    }
    const body = Buffer.from(JSON.stringify(message), "utf8");
    const header = Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii");
    this.proc.stdin.write(Buffer.concat([header, body]));
  }

  private drainBuffer(): void {
    while (true) {
      const headerEnd = this.buffer.indexOf("\r\n\r\n");
      if (headerEnd === -1) {
        return;
      }
      const headerText = this.buffer.slice(0, headerEnd).toString("ascii");
      const match = /Content-Length:\s*(\d+)/i.exec(headerText);
      if (!match) {
        // Discard malformed header up to separator.
        this.buffer = this.buffer.slice(headerEnd + 4);
        continue;
      }
      const contentLength = Number.parseInt(match[1], 10);
      const messageEnd = headerEnd + 4 + contentLength;
      if (this.buffer.length < messageEnd) {
        return;
      }
      const bodyText = this.buffer.slice(headerEnd + 4, messageEnd).toString("utf8");
      this.buffer = this.buffer.slice(messageEnd);

      try {
        const msg = JSON.parse(bodyText) as JsonRpcMessage;
        this.handleMessage(msg);
      } catch (err) {
        this.callbacks.onLog?.(
          `[fermix lsp] failed to parse JSON-RPC message: ${String(err)}`
        );
      }
    }
  }

  private handleMessage(msg: JsonRpcMessage): void {
    if (this.initId !== null && msg.id === this.initId && !this.initialized) {
      if (msg.error) {
        this.callbacks.onError?.(new Error(msg.error.message));
      }
      this.initialized = true;
      this.initId = null;
      this.sendRaw({ jsonrpc: "2.0", method: "initialized", params: {} });
      for (const queued of this.pendingMessages) {
        this.sendRaw(queued);
      }
      this.pendingMessages = [];
      return;
    }

    if (msg.id !== undefined && msg.method === undefined) {
      if (typeof msg.id === "number") {
        const pending = this.pendingRequests.get(msg.id);
        if (pending) {
          this.pendingRequests.delete(msg.id);
          if (msg.error) {
            pending.reject(new Error(msg.error.message));
          } else {
            pending.resolve(msg.result ?? null);
          }
        }
      }
      return;
    }

    if (
      msg.method === "textDocument/publishDiagnostics" &&
      msg.params &&
      typeof msg.params === "object"
    ) {
      const params = msg.params as { uri?: unknown; diagnostics?: unknown };
      if (typeof params.uri === "string" && Array.isArray(params.diagnostics)) {
        this.callbacks.onDiagnostics(params.uri, params.diagnostics as LspDiagnostic[]);
      }
    }
  }
}
