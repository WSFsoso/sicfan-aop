#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p lib/native
if command -v xcrun >/dev/null 2>&1; then
  xcrun swiftc -O native/macos-keychain.swift -o lib/native/aop-keychain
else
  swiftc -O native/macos-keychain.swift -o lib/native/aop-keychain
fi
chmod 755 lib/native/aop-keychain
echo "built lib/native/aop-keychain"
