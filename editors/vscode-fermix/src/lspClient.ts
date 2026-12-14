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

export interface LspClientCallbacks {
  onDiagnostics: (uri: string, diagnostics: LspDiagnostic[]) => void;
  onLog?: (message: string) => void;
  onError?: (error: Error) => void;
}

interface JsonRpcMessage {
  jsonrpc: "2.0";
  id?: number;
  method?: string;
  params?: unknown;
  result?: unknown;
  error?: { code: number; message: string };
}

/**
 * Minimal zero-dependency JSON-RPC 2.0 stdio client for `fermix lsp` fallback.
 */
export class FermixLspClient {
  private readonly command: string;
  private readonly args: string[];
  private readonly cwd: string | undefined;
  private readonly callbacks: LspClientCallbacks;
  private proc: ChildProcessWithoutNullStreams | null = null;
  private buffer: Buffer = Buffer.alloc(0);
  private nextId = 1;
  private initialized = false;
  private pendingMessages: JsonRpcMessage[] = [];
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
      this.proc = null;
      this.initialized = false;
    });

    this.proc.on("exit", (code, signal) => {
      this.callbacks.onLog?.(
        `[fermix lsp] exited (code=${String(code)}, signal=${String(signal)})`
      );
      this.proc = null;
      this.initialized = false;
    });

    const initId = this.nextId++;
    this.sendRaw({
      jsonrpc: "2.0",
      id: initId,
      method: "initialize",
      params: {
        processId: process.pid,
        rootUri,
        capabilities: {
          textDocument: {
            publishDiagnostics: {}
          }
        }
      }
    });

    return true;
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
    // Response to initialize request (id === 1).
    if (msg.id === 1 && !this.initialized) {
      this.initialized = true;
      this.sendRaw({ jsonrpc: "2.0", method: "initialized", params: {} });
      for (const queued of this.pendingMessages) {
        this.sendRaw(queued);
      }
      this.pendingMessages = [];
      return;
    }

    if (msg.method === "textDocument/publishDiagnostics" && msg.params && typeof msg.params === "object") {
      const params = msg.params as { uri?: unknown; diagnostics?: unknown };
      if (typeof params.uri === "string" && Array.isArray(params.diagnostics)) {
        this.callbacks.onDiagnostics(params.uri, params.diagnostics as LspDiagnostic[]);
      }
    }
  }
}
