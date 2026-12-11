"""Keep a bounded number of immutable Atlas assets for already-open tabs."""
from __future__ import annotations

import argparse
from filecmp import cmp
import json
from pathlib import Path
import re
from shutil import copy2

MANIFEST = "asset-generations.json"
MAX_PRIOR = 6
MAX_ASSETS = 512
MAX_BYTES = 20 * 1024 * 1024  # The entire current production assets folder is under 3 MB.
MAX_MANIFEST_BYTES = 512 * 1024
HASHED = re.compile(r"[A-Za-z0-9_.-]+-[A-Za-z0-9_-]{8}\.(?:m?js|css|woff2?|ttf|otf|wasm|svg|png|jpe?g|webp|gif|avif)")


def valid_name(name):
    return isinstance(name, str) and len(name) <= 255 and not name.startswith(".") and HASHED.fullmatch(name) is not None


def immutable_names(folder):
    return sorted(p.name for p in folder.iterdir() if valid_name(p.name) and regular_file(p)) if folder.is_dir() else []


def regular_file(path):
    return not path.is_symlink() and path.is_file()


def previous_generations(previous):
    path = previous / MANIFEST
    if not path.exists() and not path.is_symlink():
        # First release with retention: the deployed assets are all one build.
        first = immutable_names(previous / "assets")
        return [first] if 0 < len(first) <= MAX_ASSETS else []
    try:
        if not regular_file(path) or path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError("not a bounded regular file")
        doc = json.loads(path.read_bytes())
        generations = doc["generations"]
        if (doc["version"] != 1 or not isinstance(generations, list)
                or not 1 <= len(generations) <= MAX_PRIOR + 1):
            raise ValueError("unknown release manifest")
        for names in generations:
            if (not isinstance(names, list) or not 1 <= len(names) <= MAX_ASSETS
                    or not all(map(valid_name, names)) or len(names) != len(set(names))):
                raise ValueError("invalid immutable asset list")
        return generations
    except (OSError, ValueError, KeyError, TypeError):
        print("::warning::Ignoring an invalid prior Atlas asset manifest")
        return []


def stage(prior: Path, incoming: Path):
    old_dir, new_dir = prior / "assets", incoming / "assets"
    current = immutable_names(new_dir)
    if not current or len(current) > MAX_ASSETS:
        raise ValueError("New Atlas bundle lacks a bounded immutable asset set")
    selected = [current]
    seen = {frozenset(current)}
    available = set(current)
    old_files = set()
    retained_bytes = 0
    for names in previous_generations(prior):
        identity = frozenset(names)
        if identity in seen:
            continue
        seen.add(identity)
        if len(selected) > MAX_PRIOR:
            break
        # An earlier entry can import any file in its old graph. Never retain a
        # partial release, nor allow an old file to overwrite the current build.
        if any(not regular_file(old_dir / name) or (name in current and
               not cmp(old_dir / name, new_dir / name, shallow=False)) for name in names):
            print("::warning::Ignoring an incomplete or conflicting prior Atlas asset generation")
            continue
        extra = identity - available
        size = sum((old_dir / name).stat().st_size for name in extra)
        if retained_bytes + size > MAX_BYTES:
            print("::warning::Atlas prior asset retention byte limit reached")
            break
        old_files.update(extra)
        available.update(extra)
        retained_bytes += size
        selected.append(sorted(identity))
    for name in sorted(old_files):
        copy2(old_dir / name, new_dir / name)
    (incoming / MANIFEST).write_text(
        json.dumps({"version": 1, "generations": selected}, separators=(",", ":")) + "\n", encoding="utf-8")
    return len(selected) - 1, len(old_files), retained_bytes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--incoming", required=True, type=Path)
    args = parser.parse_args()
    releases, files, size = stage(args.previous, args.incoming)
    print(f"Retained {releases} prior Atlas generations, {files} unique files, {size} bytes")


if __name__ == "__main__":
    main()
