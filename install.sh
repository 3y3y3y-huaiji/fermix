#!/bin/sh
# Fermix Stage-1 Zero-Rust Installer
# Builds and installs `fermix1` directly from the C23 seed and runtime.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/3y3y3y-huaiji/fermix/main/install.sh | sh
#   sh install.sh [--prefix <dir>] [--from-local] [--cc <compiler>] [--help]

set -eu

REPO_RAW_BASE="${FERMIX_RAW_BASE_URL:-https://raw.githubusercontent.com/3y3y3y-huaiji/fermix/main}"
PREFIX="${HOME}/.local"
FROM_LOCAL=0
USER_CC=""

usage() {
    cat <<'EOF'
Fermix Stage-1 Zero-Rust Installer

Usage:
  install.sh [OPTIONS]

Options:
  --prefix <dir>   Install directory prefix (default: $HOME/.local)
  --from-local     Build from local repository checkout instead of downloading
  --cc <compiler>  C23 compiler to use (e.g. gcc, clang, "zig cc")
  -h, --help       Show this help message and exit

Environment:
  CC               Fallback C23 compiler if --cc is not specified
EOF
}

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix)
            [ $# -ge 2 ] || die "--prefix requires a directory argument"
            PREFIX="$2"
            shift 2
            ;;
        --prefix=*)
            PREFIX="${1#*=}"
            [ -n "$PREFIX" ] || die "--prefix requires a non-empty directory"
            shift
            ;;
        --from-local)
            FROM_LOCAL=1
            shift
            ;;
        --cc)
            [ $# -ge 2 ] || die "--cc requires a compiler argument"
            USER_CC="$2"
            shift 2
            ;;
        --cc=*)
            USER_CC="${1#*=}"
            [ -n "$USER_CC" ] || die "--cc requires a non-empty compiler"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "unknown option: $1 (run with --help for usage)"
            ;;
    esac
done

TMP_DIR=""
cleanup() {
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT INT TERM

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/fermix-install.XXXXXX")"

# --- 1. Probe C23 compiler: --cc -> $CC -> gcc -> clang -> zig cc ---

PROBE_C="${TMP_DIR}/c23_probe.c"
cat <<'EOF' > "$PROBE_C"
#include <stddef.h>
static constexpr int k_ok = 0;
int main(void) {
    void *p = nullptr;
    (void)p;
    return k_ok;
}
EOF

CC_BIN=""
CC_SUB=""
CC_DISPLAY=""

probe_compiler() {
    cand="$1"
    if [ -z "$cand" ]; then
        return 1
    fi
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -std=c23 -x c -fsyntax-only "$PROBE_C" >/dev/null 2>&1; then
            CC_BIN="$cand"
            CC_SUB=""
            CC_DISPLAY="$cand"
            return 0
        fi
        return 1
    fi
    # Handle two-word compiler invocations such as "zig cc"
    # shellcheck disable=SC2086
    set -- $cand
    if [ $# -eq 2 ] && command -v "$1" >/dev/null 2>&1; then
        if "$1" "$2" -std=c23 -x c -fsyntax-only "$PROBE_C" >/dev/null 2>&1; then
            CC_BIN="$1"
            CC_SUB="$2"
            CC_DISPLAY="$1 $2"
            return 0
        fi
    fi
    return 1
}

if [ -n "$USER_CC" ]; then
    probe_compiler "$USER_CC" || die "compiler '$USER_CC' is not available or does not support -std=c23"
else
    ENV_CC="${CC:-}"
    if [ -n "$ENV_CC" ] && probe_compiler "$ENV_CC"; then
        :
    elif probe_compiler "gcc"; then
        :
    elif probe_compiler "clang"; then
        :
    elif probe_compiler "zig cc"; then
        :
    else
        die "no C23-capable compiler found (tried: \$CC, gcc, clang, zig cc). Install GCC 14+, Clang 18+, or Zig, or pass --cc <compiler>."
    fi
fi

printf 'Using C23 compiler: %s\n' "$CC_DISPLAY"

# --- 2. Locate local checkout or download seed + runtime ---

has_local_sources() {
    dir="$1"
    [ -f "${dir}/bootstrap/seed/fermix1.c" ] &&
        [ -f "${dir}/crates/fermix-std/runtime/fermix_std.c" ] &&
        [ -f "${dir}/crates/fermix-std/runtime/fermix_std.h" ]
}

download_file() {
    url="$1"
    dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$url" -o "$dest"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$dest" "$url"
    else
        die "neither curl nor wget is available to download Fermix sources"
    fi
}

LOCAL_ROOT=""
if has_local_sources "."; then
    LOCAL_ROOT="."
else
    SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || true)"
    if [ -n "$SCRIPT_DIR" ] && has_local_sources "$SCRIPT_DIR"; then
        LOCAL_ROOT="$SCRIPT_DIR"
    fi
fi

if [ "$FROM_LOCAL" -eq 1 ]; then
    [ -n "$LOCAL_ROOT" ] || die "--from-local specified, but bootstrap/seed/fermix1.c and crates/fermix-std/runtime/fermix_std.{c,h} were not found"
    SEED_C="${LOCAL_ROOT}/bootstrap/seed/fermix1.c"
    RUNTIME_DIR="${LOCAL_ROOT}/crates/fermix-std/runtime"
    STD_C="${RUNTIME_DIR}/fermix_std.c"
    printf 'Source: local checkout (%s)\n' "$LOCAL_ROOT"
elif [ -n "$LOCAL_ROOT" ]; then
    SEED_C="${LOCAL_ROOT}/bootstrap/seed/fermix1.c"
    RUNTIME_DIR="${LOCAL_ROOT}/crates/fermix-std/runtime"
    STD_C="${RUNTIME_DIR}/fermix_std.c"
    printf 'Source: local checkout (%s)\n' "$LOCAL_ROOT"
else
    SEED_C="${TMP_DIR}/fermix1.c"
    RUNTIME_DIR="${TMP_DIR}"
    STD_C="${TMP_DIR}/fermix_std.c"
    STD_H="${TMP_DIR}/fermix_std.h"
    printf 'Downloading Fermix C23 seed and runtime from %s ...\n' "$REPO_RAW_BASE"
    download_file "${REPO_RAW_BASE}/bootstrap/seed/fermix1.c" "$SEED_C"
    download_file "${REPO_RAW_BASE}/crates/fermix-std/runtime/fermix_std.c" "$STD_C"
    download_file "${REPO_RAW_BASE}/crates/fermix-std/runtime/fermix_std.h" "$STD_H"
fi

# --- 3. Compile, strip, install, and verify ---

BUILD_BIN="${TMP_DIR}/fermix1"
printf 'Compiling fermix1 (-std=c23 -O2) ...\n'
if [ -n "$CC_SUB" ]; then
    "$CC_BIN" "$CC_SUB" -std=c23 -O2 -I"$RUNTIME_DIR" "$SEED_C" "$STD_C" -o "$BUILD_BIN"
else
    "$CC_BIN" -std=c23 -O2 -I"$RUNTIME_DIR" "$SEED_C" "$STD_C" -o "$BUILD_BIN"
fi

STRIPPED_NOTE="unstripped"
if command -v strip >/dev/null 2>&1; then
    if strip "$BUILD_BIN" 2>/dev/null; then
        STRIPPED_NOTE="stripped"
    fi
fi

INSTALL_DIR="${PREFIX}/bin"
INSTALL_BIN="${INSTALL_DIR}/fermix1"
mkdir -p "$INSTALL_DIR"
cp "$BUILD_BIN" "$INSTALL_BIN"
chmod 755 "$INSTALL_BIN"

printf 'Verifying %s version ...\n' "$INSTALL_BIN"
"$INSTALL_BIN" version

SIZE_BYTES="$(wc -c < "$INSTALL_BIN" | tr -d '[:space:]')"
SIZE_KIB_INT=$((SIZE_BYTES / 1024))
SIZE_KIB_DEC=$(((SIZE_BYTES % 1024) * 10 / 1024))

printf 'Installed: %s (%s bytes / %s.%s KiB, %s)\n' \
    "$INSTALL_BIN" "$SIZE_BYTES" "$SIZE_KIB_INT" "$SIZE_KIB_DEC" "$STRIPPED_NOTE"

case ":${PATH:-}:" in
    *":${INSTALL_DIR}:"*)
        ;;
    *)
        printf 'Note: add %s to your PATH to run `fermix1` directly.\n' "$INSTALL_DIR"
        ;;
esac
