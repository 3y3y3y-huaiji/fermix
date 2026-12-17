# fermix-fmt

Standalone pure-Fermix source formatter (zero Rust, sibling binary to `fermix`).

## Behaviour

- Canonical 4-space indentation per block brace level.
- Normalizes token spacing (`x: i64 = 1;`, `->`, `!`, `.[T]`, `.inout.`, `*var T`).
- Enforces E3 canonical syntax: parenthesizes `where requires(...)` / `ensures(...)` /
  `invariant(...)` predicates and strips redundant `let` parameter modifiers (`x: T`).
- Keeps block braces multiline while keeping struct literals inline (`Point.{ x: 1, y: 2 }`).
- Preserves line comments, nested block comments, trailing comments, blank lines, and
  user line breaks (continuation lines re-indented).
- Formats stdin by default, or a file to stdout; `--write`/`-w` updates the file in place.

## CLI

```text
fermix-fmt [--check] [--write|-w] [file.fmx]
fermix-fmt --version | --help
```

Exit codes: `0` success / already formatted, `1` `--check` detected differences,
`2` usage or I/O error.

## Build & Test

```sh
python3 tools/fermix-fmt/build.py --out /tmp/fermix-fmt
python3 tools/fermix-fmt/verify.py
```

`fermix-fmt` is emitted from `fermix_fmt.fmx` by the Stage-1 compiler and linked
against the pure-C runtime `runtime/fermix_std.c`; it is intentionally kept out of the
core `fermix` binary to preserve the 1 MiB core budget.
