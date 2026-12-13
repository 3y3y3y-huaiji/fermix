# Fermix for Visual Studio Code

Minimal, zero-dependency syntax highlighting and language configuration for the Fermix (`.fmx`) programming language.

## Features

- Syntax highlighting for ADR-11 Fermix declarations, control flow, builtin capabilities (`Mem`, `Asm`, `FFI`), primitive types, attributes/intrinsics (`@zeroed`, `@must_use`, `@export`, `@align`, `@packed`, `@comptime`), comments, strings/escapes, numeric literals, and operators (`=>`, `->`, `..=`, `..`, `*var`, `?`, `!`).
- Line (`//`) and block (`/* ... */`) comment toggling, bracket matching, auto-closing pairs, and surrounding pairs.

## Install / Sideload

Copy or symlink this folder into your VS Code extensions directory, then reload VS Code (`Developer: Reload Window`):

### Linux / macOS

```sh
mkdir -p ~/.vscode/extensions
cp -r editors/vscode-fermix ~/.vscode/extensions/fermix
```

Or create a symlink to track updates from your checkout directly:

```sh
mkdir -p ~/.vscode/extensions
ln -s "$(pwd)/editors/vscode-fermix" ~/.vscode/extensions/fermix
```

### Windows (PowerShell)

```powershell
New-Item -ItemType Directory -Force "$HOME\.vscode\extensions" | Out-Null
Copy-Item -Recurse -Force "editors\vscode-fermix" "$HOME\.vscode\extensions\fermix"
```
