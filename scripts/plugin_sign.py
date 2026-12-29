#!/usr/bin/env python3
"""Offline Ed25519 key generation and signing for AOP third-party plugins.

Produces the exact JSON payload expected by ``POST /api/v1/admin/plugins/install``
without installing any Python dependencies beyond ``cryptography`` (already in
the server venv). Never executes plugin code and never prints private keys to
stdout (private keys are written to files with 0600 permissions on POSIX).

Usage:
  python scripts/plugin_sign.py keygen --out-dir /secure/keys --name publisher
  python scripts/plugin_sign.py pack --dir plugins/my-plugin \
      --key /secure/keys/publisher_ed25519 --permissions network --out bundle.json
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from cryptography.exceptions import InvalidSignature  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: E402
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

EXCLUDED_DIRS = {"node_modules", ".git", "__pycache__"}
EXCLUDED_NAMES = {".DS_Store"}


def collect_blobs(plugin_dir: Path) -> dict[str, bytes]:
    blobs: dict[str, bytes] = {}
    for path in sorted(plugin_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(plugin_dir).as_posix()
        parts = rel.split("/")
        if any(p in EXCLUDED_DIRS for p in parts):
            continue
        if path.name in EXCLUDED_NAMES or path.suffix == ".pyc":
            continue
        if path.name == ".aop-package-meta.json":
            continue
        blobs[rel] = path.read_bytes()
    return blobs


def compute_tree_sha256(blobs: dict[str, bytes]) -> str:
    import hashlib

    tree = hashlib.sha256()
    for rel in sorted(blobs):
        import hashlib as _h

        digest = _h.sha256(blobs[rel]).hexdigest()
        tree.update(f"{rel}:{len(blobs[rel])}:{digest}\n".encode("utf-8"))
    return tree.hexdigest()


def signing_payload(name: str, version: str, tree_sha256: str, permissions: list[str]) -> bytes:
    return json.dumps(
        {
            "name": name,
            "permissions": sorted(set(permissions)),
            "tree_sha256": tree_sha256,
            "version": version,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def pack_plugin(plugin_dir: Path, private_key_path: Path, permissions: list[str]) -> dict:
    import hashlib

    pkg = json.loads((plugin_dir / "package.json").read_text(encoding="utf-8"))
    blobs = collect_blobs(plugin_dir)
    tree = compute_tree_sha256(blobs)
    raw_priv = base64.b64decode(private_key_path.read_text(encoding="utf-8").strip())
    priv = Ed25519PrivateKey.from_private_bytes(raw_priv)
    pub_raw = priv.public_key().public_bytes_raw()
    key_id = hashlib.sha256(pub_raw).hexdigest()[:32]
    sig = priv.sign(signing_payload(pkg["name"], pkg["version"], tree, permissions))
    return {
        "name": pkg["name"],
        "version": pkg["version"],
        "tree_sha256": tree,
        "permissions": sorted(set(permissions)),
        "files": {rel: base64.b64encode(data).decode("ascii") for rel, data in blobs.items()},
        "signature": base64.b64encode(sig).decode("ascii"),
        "key_id": key_id,
        "public_key": base64.b64encode(pub_raw).decode("ascii"),
    }


def keygen(out_dir: Path, name: str) -> dict:
    import hashlib

    out_dir.mkdir(parents=True, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    priv_raw = priv.private_bytes_raw()
    pub_raw = priv.public_key().public_bytes_raw()
    key_file = out_dir / f"{name}_ed25519"
    pub_file = out_dir / f"{name}_ed25519.pub"
    key_file.write_text(base64.b64encode(priv_raw).decode("ascii") + "\n", encoding="utf-8")
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    pub_file.write_text(base64.b64encode(pub_raw).decode("ascii") + "\n", encoding="utf-8")
    return {
        "private_key_file": str(key_file),
        "public_key": base64.b64encode(pub_raw).decode("ascii"),
        "key_id": hashlib.sha256(pub_raw).hexdigest()[:32],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    kg = sub.add_parser("keygen")
    kg.add_argument("--out-dir", required=True, type=Path)
    kg.add_argument("--name", default="publisher")
    pk = sub.add_parser("pack")
    pk.add_argument("--dir", required=True, type=Path)
    pk.add_argument("--key", required=True, type=Path)
    pk.add_argument("--permissions", nargs="*", default=[])
    pk.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "keygen":
        result = keygen(args.out_dir, args.name)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    bundle = pack_plugin(args.dir, args.key, list(args.permissions or []))
    args.out.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    public_view = {k: v for k, v in bundle.items() if k not in {"files", "public_key"}}
    public_view["file_count"] = len(bundle["files"])
    print(json.dumps(public_view, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
