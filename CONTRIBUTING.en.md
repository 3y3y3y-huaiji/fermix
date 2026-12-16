[简体中文](CONTRIBUTING.md) | English

# Contributing to the Fermix Programming Language

Thanks for helping build Fermix. This repository follows an independent single-maintainer (BDFL) governance model backed by deterministic mechanical gates and disciplined AI-agent workflows (see [AGENTS.md](AGENTS.md) and [docs/DECISIONS.en.md](docs/DECISIONS.en.md)).

## Ground Rules

- **Mechanical gates over prose**: Grammar, ownership/type checks, ABI layouts, cross-platform toolchain discovery, and repo hygiene are enforced by automated tests and `scripts/verify-governance.py`.
- **SPEC as SSOT**: Any change to language syntax, diagnostic codes, or ABI guarantees must update [SPEC.md](SPEC.md) and unit tests in the same pull request.
- **ADR before architectural shifts**: Major semantic, pipeline, or backend decisions must be recorded in [docs/DECISIONS.md](docs/DECISIONS.md) and [docs/DECISIONS.en.md](docs/DECISIONS.en.md) first.
- **Wheel-driven compiler stress testing**: Validate the compiler by building real-world pure-Fermix infrastructure (crypto primitives, codecs, protocol parsers, resilient ABI gateways) under dual C23 (ASan+UBSan) and `#![forbid(unsafe_code)]` Rust hosts. Never silently work around compiler bugs discovered along the way—capture a minimal reproducer and fix or track them directly.
- **Contract-scoped test organization**: Organize tests by module, function, or language contract boundary rather than creating files or appending tail regression cases per patch, PR, or ADR. When changing behavior without expanding the public API or language surface, update or consolidate existing capability tests in place. Name test files and cases for the contract behavior they verify—never for patch/ADR/Issue narratives—keep cross-module scenario tests concise, and wire every test suite into CI (no orphan scripts).
- **Toolchain-neutral & zero external dependencies**: Keep `crates/*` free of external Cargo dependencies and never hardcode host compiler paths.

## Typical Workflow

1. Branch off the latest `main` (`feat/*`, `fix/*`, `agent/*`); never push directly to `main`.
2. Keep changes focused and reviewable; avoid unrelated refactors.
3. Run the default zero-Rust Stage-1 verification gates before opening a PR:
   ```sh
   python3 scripts/verify-bootstrap.py
   python3 scripts/verify-abi-v1-rc.py
   python3 scripts/verify-governance.py
   python3 -m unittest discover -s tests -v
   ```
   *(If maintaining the mechanically frozen Rust Stage-0 reference under `crates/` with a `stage0-break-glass` label per [docs/STAGE0_FREEZE.md](docs/STAGE0_FREEZE.md), also run `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets -- -D warnings`, `RUSTFLAGS="-D warnings" cargo test --workspace`, and `python3 scripts/verify-bootstrap.py --with-stage0`.)*
4. Use an English Conventional Commits PR title (e.g. `feat(check): enforce definition-site generic bounds`) place a plain `## 简体中文` section at the top before `## Summary` (do not wrap it in `<details>`, which GitHub Mobile collapses), and check only the verification items you actually ran in `.github/PULL_REQUEST_TEMPLATE.md`.

## Contact

Open an Issue or Discussion on [fermix-lang/fermix](https://github.com/fermix-lang/fermix), or email <sumingkai1@outlook.com>.
