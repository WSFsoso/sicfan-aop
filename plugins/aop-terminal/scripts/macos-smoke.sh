#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This script must run on macOS." >&2
  exit 1
fi

echo "== SicFAN DSH Terminal macOS smoke =="
echo "root: $ROOT"
echo "node: $(node --version 2>/dev/null || echo missing)"

if ! command -v node >/dev/null 2>&1; then
  echo "Node.js 24+ is required." >&2
  exit 1
fi

echo "== build Keychain helper =="
./scripts/build-macos-keychain.sh
HELPER="$ROOT/lib/native/aop-keychain"
test -x "$HELPER"

echo "== Keychain helper round trip =="
SMOKE_ACCOUNT="aop-smoke-$$"
cleanup() {
  printf '' | "$HELPER" delete "$SMOKE_ACCOUNT" >/dev/null 2>&1 || true
  printf '' | "$HELPER" delete "device-1" >/dev/null 2>&1 || true
}
trap cleanup EXIT
printf 'aop-macos-smoke-secret' | "$HELPER" set "$SMOKE_ACCOUNT"
GOT="$(printf '' | "$HELPER" get "$SMOKE_ACCOUNT")"
if [[ "$GOT" != "aop-macos-smoke-secret" ]]; then
  echo "Keychain round trip failed." >&2
  exit 1
fi
printf '' | "$HELPER" delete "$SMOKE_ACCOUNT"
echo "Keychain round trip: OK"

echo "== plugin tests (Keychain backend) =="
TMP_HOME="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME"; cleanup' EXIT
DSH_HOME="$TMP_HOME" AOP_KEYCHAIN_HELPER="$HELPER" node --test test.mjs

echo "== DSH entry detection =="
if [[ -n "${DSH_ENTRY:-}" ]]; then
  echo "DSH_ENTRY=$DSH_ENTRY"
elif command -v dsh >/dev/null 2>&1; then
  echo "dsh=$(command -v dsh)"
else
  echo "dsh not on PATH; use /aop-config dsh-entry <absolute-path>" >&2
fi

echo
echo "Automated macOS checks passed."
echo "Manual follow-up:"
echo "1. Install/enable aop-dsh-terminal in DSH."
echo "2. /aop-config dsh-entry <absolute path to DSH bin.js> if Finder launch."
echo "3. /aop-pair <server-url> <pairing-code>."
echo "4. /aop-status shows macOS Keychain."
echo "5. Close and reopen DSH; run /aop-status and /aop-rotate."
echo "Report any failure with the exact command and output."
