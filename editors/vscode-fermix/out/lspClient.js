"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.FermixLspClient = void 0;
const child_process_1 = require("child_process");
/**
 * Minimal zero-dependency JSON-RPC 2.0 stdio client for the standalone
 * `fermix-lsp` server (and legacy `fermix lsp` fallback).
 */
class FermixLspClient {
    command;
    args;
    cwd;
    callbacks;
    proc = null;
    buffer = Buffer.alloc(0);
    nextId = 1;
    initId = null;
    initialized = false;
    pendingMessages = [];
    pendingRequests = new Map();
    disposed = false;
    constructor(command, args, cwd, callbacks) {
        this.command = command;
        this.args = args;
        this.cwd = cwd;
        this.callbacks = callbacks;
    }
    start(rootUri) {
        if (this.proc || this.disposed) {
            return this.proc !== null;
        }
        try {
            this.proc = (0, child_process_1.spawn)(this.command, this.args, {
                cwd: this.cwd,
                stdio: ["pipe", "pipe", "pipe"],
                windowsHide: true
            });
        }
        catch (err) {
            this.callbacks.onError?.(err instanceof Error ? err : new Error(String(err)));
            return false;
        }
        this.proc.stdout.on("data", (chunk) => {
            this.buffer = Buffer.concat([this.buffer, chunk]);
            this.drainBuffer();
        });
        this.proc.stderr.on("data", (chunk) => {
            const text = chunk.toString("utf8").trim();
            if (text.length > 0) {
                this.callbacks.onLog?.(`[fermix lsp stderr] ${text}`);
            }
        });
        this.proc.on("error", (err) => {
            this.callbacks.onError?.(err);
            this.rejectAllPending(err);
            this.proc = null;
            this.initialized = false;
        });
        this.proc.on("exit", (code, signal) => {
            this.callbacks.onLog?.(`[fermix lsp] exited (code=${String(code)}, signal=${String(signal)})`);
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
    request(method, params) {
        if (this.disposed || !this.proc) {
            return Promise.reject(new Error("fermix-lsp client is not running"));
        }
        const id = this.nextId++;
        return new Promise((resolve, reject) => {
            this.pendingRequests.set(id, {
                resolve: (value) => resolve(value),
                reject
            });
            this.sendOrQueue({ jsonrpc: "2.0", id, method, params });
        });
    }
    didOpen(uri, languageId, version, text) {
        this.sendOrQueue({
            jsonrpc: "2.0",
            method: "textDocument/didOpen",
            params: {
                textDocument: { uri, languageId, version, text }
            }
        });
    }
    didChange(uri, version, text) {
        this.sendOrQueue({
            jsonrpc: "2.0",
            method: "textDocument/didChange",
            params: {
                textDocument: { uri, version },
                contentChanges: [{ text }]
            }
        });
    }
    didSave(uri, text) {
        this.sendOrQueue({
            jsonrpc: "2.0",
            method: "textDocument/didSave",
            params: {
                textDocument: { uri },
                text
            }
        });
    }
    didClose(uri) {
        this.sendOrQueue({
            jsonrpc: "2.0",
            method: "textDocument/didClose",
            params: {
                textDocument: { uri }
            }
        });
    }
    dispose() {
        if (this.disposed) {
            return;
        }
        this.disposed = true;
        this.rejectAllPending(new Error("fermix-lsp client disposed"));
        if (this.proc) {
            try {
                this.sendRaw({ jsonrpc: "2.0", id: this.nextId++, method: "shutdown", params: null });
                this.sendRaw({ jsonrpc: "2.0", method: "exit", params: null });
            }
            catch {
                // Ignore write errors during shutdown.
            }
            this.proc.kill();
            this.proc = null;
        }
        this.initialized = false;
        this.pendingMessages = [];
    }
    rejectAllPending(error) {
        for (const pending of this.pendingRequests.values()) {
            pending.reject(error);
        }
        this.pendingRequests.clear();
    }
    sendOrQueue(message) {
        if (!this.initialized) {
            this.pendingMessages.push(message);
            return;
        }
        this.sendRaw(message);
    }
    sendRaw(message) {
        if (!this.proc || !this.proc.stdin.writable) {
            return;
        }
        const body = Buffer.from(JSON.stringify(message), "utf8");
        const header = Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii");
        this.proc.stdin.write(Buffer.concat([header, body]));
    }
    drainBuffer() {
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
                const msg = JSON.parse(bodyText);
                this.handleMessage(msg);
            }
            catch (err) {
                this.callbacks.onLog?.(`[fermix lsp] failed to parse JSON-RPC message: ${String(err)}`);
            }
        }
    }
    handleMessage(msg) {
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
                    }
                    else {
                        pending.resolve(msg.result ?? null);
                    }
                }
            }
            return;
        }
        if (msg.method === "textDocument/publishDiagnostics" &&
            msg.params &&
            typeof msg.params === "object") {
            const params = msg.params;
            if (typeof params.uri === "string" && Array.isArray(params.diagnostics)) {
                this.callbacks.onDiagnostics(params.uri, params.diagnostics);
            }
        }
    }
}
exports.FermixLspClient = FermixLspClient;
