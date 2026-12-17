# Fermix for Visual Studio Code

Zero-dependency language support for the Fermix (`.fmx`) programming language:

- **Syntax highlighting & language configuration** (`syntaxes/fermix.tmLanguage.json`).
- **Native Stage-1 diagnostics**: runs `fermix check --format=json` on open, save,
  and debounced edit, mapping JSON diagnostics (`file`, `line`, `col`/`column`,
  `code`, `function`, `message`, `hint`) into native VS Code Problems entries.
- **Standalone `fermix-lsp` integration** (pure Fermix JSON-RPC stdio server):
  - Go to definition (`textDocument/definition`) for functions, structs, enums,
    interfaces, types, constants, locals, parameters, and fields.
  - Hover types/signatures (`textDocument/hover`).
  - Completion (`textDocument/completion`): typing `vec.` or any `Vec[...]` binding
    offers `.inout.` mutating methods (`inout.push`, `inout.pop`, `inout.get`,
    `inout.set`, `inout.swap`, `inout.clear`, `inout.len`, `inout.cap`,
    `inout.is_empty`) and the `.sink.` consuming `sink.drop` method.
  - `textDocument/publishDiagnostics` fallback (lexical/structural diagnostics and
    method receiver-mode `E1007`) when compiler diagnostics are disabled or
    `fermix` is unavailable.
- **Formatting via standalone `fermix-fmt`**: document formatting provider plus
  `Fermix: Format Document`, preserving comments and trivia.

## Configuration

| Setting | Default | Description |
| --- | --- | --- |
| `fermix.compilerPath` | `"fermix"` | Path to the `fermix` executable used for `check --format=json`. |
| `fermix.useStage1Diagnostics` | `true` | Enable native `fermix check --format=json` diagnostics. Set `false` to use `fermix-lsp` diagnostics directly. |
| `fermix.diagnosticsOnChange` | `true` | Run diagnostics automatically as you type (debounced). |
| `fermix.diagnosticsDebounceMs` | `350` | Debounce delay in milliseconds before checking unsaved edits. |
| `fermix.lspPath` | `"fermix-lsp"` | Standalone language server executable (use `fermix` with args `["lsp"]` for legacy fallback). |
| `fermix.lspArgs` | `[]` | Arguments passed to `fermix.lspPath`. |
| `fermix.enableLsp` | `true` | Enable `fermix-lsp` definition, hover, and completion features. |
| `fermix.enableLspFallback` | `true` | Fall back to `fermix-lsp` diagnostics when `fermix.compilerPath` is missing. |
| `fermix.formatterPath` | `"fermix-fmt"` | Standalone formatter executable (receives buffer text via stdin). |
| `fermix.formatterArgs` | `[]` | Extra arguments passed to `fermix.formatterPath`. |

## Commands

- `Fermix: Check Current File` (`fermix.checkCurrentFile`)
- `Fermix: Format Document` (`fermix.formatDocument`)
- `Fermix: Restart Language Server` (`fermix.restartLanguageServer`)

## Install / Sideload

```sh
mkdir -p ~/.vscode/extensions
ln -s "$(pwd)/editors/vscode-fermix" ~/.vscode/extensions/fermix
```

Then reload VS Code (`Developer: Reload Window`).

## Development, Testing & Packaging

```sh
cd editors/vscode-fermix
npm install
npm run typecheck      # tsc --noEmit -p .
npm run compile        # tsc -p . -> emits out/*.js
npm test               # node --test test/*.test.mjs
npm run package        # npx --yes @vscode/vsce package --no-dependencies
```

`fermix-lsp` and `fermix-fmt` are sibling pure-Fermix tools built from
`tools/fermix-lsp/` and `tools/fermix-fmt/`; place them on `PATH` or point
`fermix.lspPath` / `fermix.formatterPath` at their built binaries.
