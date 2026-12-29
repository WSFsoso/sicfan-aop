#!/usr/bin/env python3
"""Supply-chain lock for first-party DSH plugins bundled with AOP.

Scope: this locks only the plugins that live in this repository under
``plugins/`` (currently just ``aop-terminal``). It is NOT a third-party
plugin allowlist and does not install, execute, or sign anything.

Usage:
  python scripts/plugin_lock.py generate   # write plugins/plugin-lock.json
  python scripts/plugin_lock.py verify     # exit 0 when files match the lock

The manifest pins:
  * plugin package name + version from package.json
  * the DSH runtime version the plugin was last verified against
  * sha256 of every tracked plugin file (path + size + digest)
  * a combined tree digest for quick comparison in reports

Excluded from hashing: node_modules/, .git/, __pycache__/, *.pyc, .DS_Store.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = ROOT / "plugins"
LOCK_PATH = PLUGIN_ROOT / "plugin-lock.json"


def _matrix_pinned_version() -> str | None:
    matrix = ROOT / "compat" / "dsh-matrix.json"
    try:
        data = json.loads(matrix.read_text(encoding="utf-8"))
        value = data["dsh"]["pinned"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


VERIFIED_DSH_VERSION = _matrix_pinned_version() or "0.2.2-rc.3"
SCHEMA_VERSION = 1
EXCLUDED_DIRS = {"node_modules", ".git", "__pycache__"}
EXCLUDED_SUFFIXES = {".pyc"}
EXCLUDED_NAMES = {".DS_Store"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_files(plugin_dir: Path) -> list[Path]:
    files: list[Path] = []
    for path in plugin_dir.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(plugin_dir)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        if path.suffix in EXCLUDED_SUFFIXES or path.name in EXCLUDED_NAMES:
            continue
        files.append(path)
    return sorted(files, key=lambda item: item.relative_to(plugin_dir).as_posix())


def build_manifest() -> dict:
    plugins: list[dict] = []
    for plugin_dir in sorted(PLUGIN_ROOT.iterdir()):
        package_path = plugin_dir / "package.json"
        if not plugin_dir.is_dir() or not package_path.is_file():
            continue
        package = json.loads(package_path.read_text(encoding="utf-8"))
        files = []
        tree = hashlib.sha256()
        for path in _iter_files(plugin_dir):
            rel = path.relative_to(plugin_dir).as_posix()
            entry = {"path": rel, "bytes": path.stat().st_size, "sha256": _sha256(path)}
            files.append(entry)
            tree.update(f"{rel}:{entry['bytes']}:{entry['sha256']}\n".encode("utf-8"))
        plugins.append(
            {
                "name": package.get("name", plugin_dir.name),
                "version": package.get("version", "0.0.0"),
                "directory": plugin_dir.name,
                "verified_dsh_version": VERIFIED_DSH_VERSION,
                "file_count": len(files),
                "tree_sha256": tree.hexdigest(),
                "files": files,
            }
        )
    return {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verified_dsh_version": VERIFIED_DSH_VERSION,
        "plugins": plugins,
    }


def _diff(locked: dict, actual: dict) -> list[str]:
    problems: list[str] = []
    locked_files = {entry["path"]: entry for entry in locked.get("files", [])}
    actual_files = {entry["path"]: entry for entry in actual.get("files", [])}
    for path in sorted(set(locked_files) | set(actual_files)):
        if path not in actual_files:
            problems.append(f"missing file: {path}")
        elif path not in locked_files:
            problems.append(f"unexpected file: {path}")
        elif locked_files[path]["sha256"] != actual_files[path]["sha256"]:
            problems.append(f"digest mismatch: {path}")
    if locked.get("version") != actual.get("version"):
        problems.append(
            f"version mismatch: locked={locked.get('version')} actual={actual.get('version')}"
        )
    if locked.get("verified_dsh_version") != actual.get("verified_dsh_version"):
        problems.append(
            "dsh version mismatch: "
            f"locked={locked.get('verified_dsh_version')} "
            f"actual={actual.get('verified_dsh_version')}"
        )
    if locked.get("tree_sha256") != actual.get("tree_sha256"):
        problems.append("tree digest mismatch")
    return problems


def verify(lock_path: Path = LOCK_PATH) -> int:
    if not lock_path.is_file():
        print(f"LOCK_MISSING {lock_path}")
        return 1
    locked = json.loads(lock_path.read_text(encoding="utf-8"))
    actual = build_manifest()
    locked_plugins = {item["name"]: item for item in locked.get("plugins", [])}
    actual_plugins = {item["name"]: item for item in actual.get("plugins", [])}
    failures = 0
    for name in sorted(set(locked_plugins) | set(actual_plugins)):
        if name not in actual_plugins:
            print(f"FAIL {name}: locked plugin is missing from plugins/")
            failures += 1
            continue
        if name not in locked_plugins:
            print(f"FAIL {name}: plugin is not present in the lock file")
            failures += 1
            continue
        problems = _diff(locked_plugins[name], actual_plugins[name])
        if problems:
            failures += 1
            print(f"FAIL {name}@{actual_plugins[name]['version']}: {'; '.join(problems)}")
        else:
            print(
                f"OK {name}@{actual_plugins[name]['version']} "
                f"files={actual_plugins[name]['file_count']} "
                f"tree={actual_plugins[name]['tree_sha256'][:16]}"
            )
    print(f"PLUGIN_LOCK_{'FAIL' if failures else 'OK'} plugins={len(actual_plugins)} failures={failures}")
    return 1 if failures else 0


def generate(lock_path: Path = LOCK_PATH) -> int:
    manifest = build_manifest()
    if not manifest["plugins"]:
        print("NO_PLUGINS_FOUND under plugins/")
        return 1
    lock_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    for item in manifest["plugins"]:
        print(
            f"LOCKED {item['name']}@{item['version']} files={item['file_count']} "
            f"tree={item['tree_sha256'][:16]}"
        )
    print(f"wrote {lock_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["generate", "verify"])
    args = parser.parse_args(argv)
    return generate() if args.action == "generate" else verify()


if __name__ == "__main__":
    sys.exit(main())
