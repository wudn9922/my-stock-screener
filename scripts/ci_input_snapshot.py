#!/usr/bin/env python3
"""Prepare and replay bounded public test inputs, independently of moving refs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

from generated_branch import Storage, git, matches

MIB = 1024 * 1024
# Core and Research exercise the complete research files (including HTTP Range).
# The Playwright site shards mock those requests and need only compact reports.
LIMITS = {"shared": 32 * MIB, "world": 8 * MIB, "research": 192 * MIB}
PACKED_LIMITS = {"shared": 5 * MIB, "world": 1 * MIB}
RETENTION_DAYS = 1
MANIFEST = "snapshot.json"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ROOT_REPORT = re.compile(r"docs/report/[a-zA-Z0-9_-]+\.(?:json|csv)")
PLAIN_PATH = re.compile(r"[a-zA-Z0-9_./^-]+")
WORLD_RECORDS = "world-records/"
WORLD_RESOLVER = Path(__file__).resolve().parents[1] / "atlas/tests/fixtures/world-records/resolve.py"
OVERLAYS = ("docs/report/research", "docs/report/financials", "docs/report/fundamentals",
            "docs/report/universe.json", "docs/report/growth.json", "docs/report/kline-corrections.json", "data")
WORLD_INDEX = "docs/report/research/world-assets.json"
WORLD_BUNDLE = (WORLD_INDEX, "docs/report/research/candles", "data/world")
REFS = {part: "refs/heads/" + branch for part, branch in
        (("main", "main"), ("generated", "generated"), ("archive", "kline-archive"))}


def text(*args):
    return git(*args).decode().strip()


def select_refs(parts):
    branches = {ref: part for part, ref in REFS.items() if part in parts}
    result = dict.fromkeys(parts)
    for line in text("ls-remote", "--refs", "origin", *branches).splitlines():
        sha, ref = line.split("\t")
        if ref not in branches or not SHA.fullmatch(sha) or result[branches[ref]] is not None:
            raise ValueError("Unexpected branch reference in CI input snapshot")
        result[branches[ref]] = sha
    return result


def resolve_commit(sha):
    if not SHA.fullmatch(sha or ""):
        raise ValueError("Expected an exact commit SHA")
    return text("rev-parse", "--verify", sha + "^{commit}")


def profile_for(path, storage):
    if not storage.moved(path) or path == "docs/report/conservative-pe-budget.json":
        return None
    if ROOT_REPORT.fullmatch(path) or matches(path, storage.append_only):
        return "shared"
    if path == WORLD_INDEX or (path.startswith("docs/report/research/candles/") and path.endswith(".json")):
        return "world"
    if path.startswith(("docs/report/research/", "docs/report/fundamentals/")) and path.endswith((".json", ".jsonl", ".csv")):
        return "research"
    # The strict public digest dry-run reads previous quarters; no raw caches.
    if path == ".cache/stock-digest-state.json":
        return "research"
    return None


def allowed_world(path):
    return re.fullmatch(r"world-records/(?:CMD|FX)-[A-Z0-9]+\.csv", path) is not None


def verify_provenance(record, head, base):
    expected = {"head", "base", "main", "generated", "archive", "worldRecords"}
    if not isinstance(record, dict) or record.keys() != expected or record["head"] != head or record["base"] != base:
        raise ValueError("Snapshot was not prepared for this PR merge commit and base")
    for key, sha in record.items():
        if sha is None and key in ("archive", "worldRecords"):
            continue
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError(f"Invalid snapshot {key} SHA")


def has_pr_changes(base, paths):
    return bool(git("diff", "--name-only", "-z", base, "HEAD", "--", *paths))


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def check_public_bytes(entries, storage):
    request = "".join(f"{sha}\n" for _, sha in entries.values()).encode()
    rows = git("cat-file", "--batch-check", data=request).decode().splitlines()
    if len(rows) != len(entries):
        raise ValueError("Incomplete CI snapshot tree")
    sizes = dict.fromkeys(LIMITS, 0)
    for (name, (_, sha)), row in zip(entries.items(), rows, strict=True):
        if not safe_path(name):
            raise ValueError(f"Unexpected CI snapshot path: {name!r}")
        actual, kind, size = row.split()
        if actual != sha or kind != "blob":
            raise ValueError(f"Invalid CI snapshot object for {name}")
        sizes[profile_for(name, storage)] += int(size)
    for profile, size in sizes.items():
        if size > LIMITS[profile]:
            raise ValueError(f"{profile} snapshot exceeds the public fixture byte budget")


def pack(output, root, names, profile, provenance):
    if len(names) != len(set(names)):
        raise ValueError("Duplicate snapshot input")
    files = {name: {"size": (root / name).stat().st_size, "sha256": sha256(root / name)}
             for name in sorted(names)}
    size = sum(meta["size"] for meta in files.values())
    if size > LIMITS[profile]:
        raise ValueError(f"{profile} snapshot exceeds the public fixture byte budget")
    document = {"version": 1, "profile": profile, "provenance": provenance, "files": files}
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        bundle.writestr(MANIFEST, json.dumps(document, sort_keys=True, separators=(",", ":")))
        for name in files:
            bundle.write(root / name, name)
    packed = output.stat().st_size
    if packed > PACKED_LIMITS[profile]:
        output.unlink()
        raise ValueError(f"{profile} snapshot exceeds the packed artifact limit")
    print(f"{profile}: {len(names)} files, {size:,} uncompressed bytes, {packed:,} packed")


def capture(base, destination):
    head = text("rev-parse", "HEAD")
    refs = select_refs(REFS)
    record = dict(head=head, base=base, **refs, worldRecords=None)
    verify_provenance(record, head, base)
    # One exact shallow fetch per input. No consumer fetches a moving generated ref.
    git("fetch", "--no-tags", "--depth=1", "origin", base, refs["generated"])
    if resolve_commit(refs["generated"]) != refs["generated"]:
        raise ValueError("Generated snapshot is not the pinned commit")
    storage = Storage()
    entries = storage.entries(refs["generated"])
    storage.validate(entries)
    selected = {name: entry for name, entry in entries.items() if profile_for(name, storage) in PACKED_LIMITS}
    if not selected or WORLD_INDEX not in selected:
        raise ValueError("Generated snapshot lacks CI report inputs")
    check_public_bytes(selected, storage)
    destination.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="ci-input-capture-") as tmp:
        root = Path(tmp)
        Storage.write_blobs(selected, root)
        if not has_pr_changes(base, WORLD_BUNDLE):
            # Only Atlas core uses this strict commodity/FX pairing. The current
            # public index may require retained CSVs newer than the PR checkout.
            from importlib.util import module_from_spec, spec_from_file_location
            spec = spec_from_file_location("ci_world_records", WORLD_RESOLVER)
            resolver = module_from_spec(spec)
            spec.loader.exec_module(resolver)
            record["worldRecords"] = resolver.resolve(
                Path("data/world"), json.loads((root / WORLD_INDEX).read_bytes()),
                root / WORLD_RECORDS, main_sha=refs["main"],
            )
        for profile in PACKED_LIMITS:
            files = [name for name in selected if profile_for(name, storage) == profile]
            if profile == "world":
                files += [p.relative_to(root).as_posix() for p in (root / WORLD_RECORDS).glob("*.csv")]
            pack(destination / (profile + ".zip"), root, files, profile, record)
    print("Pinned CI inputs:", json.dumps(record, sort_keys=True))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write("### Pinned public CI inputs\n\n")
            for key, sha in record.items():
                out.write(f"- {key}: `{sha or 'not used / unavailable'}`\n")
            out.write(f"\nCompact public fixtures are kept for {RETENTION_DAYS} day; full research reads the exact generated commit.\n")
            out.write("The archive SHA is provenance only; full archive bytes are not retained.\n")


def safe_path(name):
    return (isinstance(name, str) and PLAIN_PATH.fullmatch(name)
            and all(part not in ("", ".", "..") for part in name.split("/")))


def unpack(path, stage, storage, head, base):
    with zipfile.ZipFile(path) as bundle:
        infos = bundle.infolist()
        names = {member.filename for member in infos}
        if len(names) != len(infos) or MANIFEST not in names or bundle.getinfo(MANIFEST).file_size > 2 * MIB:
            raise ValueError("Invalid snapshot file inventory")
        document = json.loads(bundle.read(MANIFEST))
        profile, record, files = (document[key] for key in ("profile", "provenance", "files"))
        if (document["version"] != 1 or profile not in PACKED_LIMITS or not isinstance(files, dict)
                or names != files.keys() | {MANIFEST} or len(files) == 0):
            raise ValueError("Invalid snapshot manifest")
        verify_provenance(record, head, base)
        if path.stat().st_size > PACKED_LIMITS[profile]:
            raise ValueError(f"{profile} snapshot exceeds the packed artifact limit")
        if sum(member.file_size for member in infos if member.filename != MANIFEST) > LIMITS[profile]:
            raise ValueError(f"{profile} snapshot exceeds the public fixture byte budget")
        for name, metadata in files.items():
            if not safe_path(name) or (profile_for(name, storage) != profile and
                                       not (profile == "world" and allowed_world(name))):
                raise ValueError(f"Unexpected snapshot member: {name!r}")
            info = bundle.getinfo(name)
            if info.file_size != metadata["size"] or not DIGEST.fullmatch(metadata["sha256"]):
                raise ValueError(f"Invalid snapshot metadata: {name}")
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            # Never extract archive metadata, links, modes or executables; only verified bytes.
            with bundle.open(name) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
            if sha256(target) != metadata["sha256"]:
                raise ValueError(f"Snapshot digest mismatch: {name}")
    return profile, record, files.keys()


def target_for(name):
    target = Path(name)
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents):
        raise ValueError(f"Refusing snapshot write through a symlink: {name}")
    if target.exists() and not target.is_file():
        raise ValueError(f"Refusing snapshot write to a nonfile: {name}")
    return target


def materialize_research(provenance, storage, stage):
    # Full public Range/coverage checks still read complete files. Keep those
    # larger files in Git, not in per-run artifacts, and never retry today's tip.
    sha = provenance["generated"]
    if subprocess.run(["git", "cat-file", "-e", sha + "^{commit}"],
                      stderr=subprocess.DEVNULL).returncode != 0:
        try:
            git("fetch", "--no-tags", "--depth=1", "origin", sha)
        except subprocess.CalledProcessError:
            raise ValueError(f"Pinned generated commit {sha} is unavailable; rerun the whole workflow for a new snapshot") from None
    if resolve_commit(sha) != sha:
        raise ValueError("Research snapshot did not resolve to the exact generated commit")
    entries = storage.entries(sha)
    storage.validate(entries)
    selected = {name: entry for name, entry in entries.items() if profile_for(name, storage) == "research"}
    if not selected:
        raise ValueError("Pinned generated snapshot lacks full research inputs")
    check_public_bytes(selected, storage)
    storage.write_blobs(selected, stage)
    return selected.keys()


def restore(base, bundles, world_destination, *, include_research=False):
    storage = Storage()
    head = text("rev-parse", "HEAD")
    with tempfile.TemporaryDirectory(prefix="ci-input-restore-") as tmp:
        stage, profiles, provenance, files = Path(tmp), set(), None, set()
        for bundle in bundles:
            profile, record, members = unpack(bundle, stage, storage, head, base)
            if profile in profiles or provenance is not None and record != provenance:
                raise ValueError("Snapshots do not share a single input envelope")
            profiles.add(profile)
            provenance = record
            files.update(members)
        if "shared" not in profiles:
            raise ValueError("Missing shared CI input snapshot")
        if include_research:
            if "world" not in profiles:
                raise ValueError("Missing compact world/rate fixture snapshot")
            files.update(materialize_research(provenance, storage, stage))
            profiles.add("research")
        world = {name for name in files if allowed_world(name)}
        if world and not world_destination:
            raise ValueError("Snapshot consumer needs an isolated world-records destination")
        if world_destination and world_destination.exists():
            raise ValueError("World-records destination already exists")
        files -= world
        tracked = set(git("ls-files", "-z", "--", "docs", ".cache").decode().split("\0"))
        for folder in (Path("docs/report"), Path(".cache")):
            tracked.update(p.as_posix() for p in folder.rglob("*") if p.is_file() or p.is_symlink())
        relevant = {name: target_for(name) for name in tracked | files if profile_for(name, storage) in profiles}
        for name, target in relevant.items():
            if matches(name, storage.append_only) and target.exists():
                if name not in files or sha256(target) != sha256(stage / name):
                    raise ValueError(f"Refusing to delete or rewrite an archived snapshot: {name}")
        for name, target in relevant.items():
            if name in files:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(stage / name, target)
            else:
                target.unlink(missing_ok=True)
        if world:
            world_destination.mkdir(parents=True, exist_ok=False)
            for name in world:
                shutil.copyfile(stage / name, world_destination / Path(name).name)
    print("Restored pinned CI inputs:", json.dumps(provenance, sort_keys=True))


def overlay(base):
    # Existing PR-specific overlays still win over artifact files. Durable records
    # otherwise stay on the PR merge commit. Keep this separate from byte replay.
    try:
        available = resolve_commit(base)
    except subprocess.CalledProcessError:
        git("fetch", "--no-tags", "--depth=1", "origin", base)
        available = resolve_commit(base)
    if available != base:
        raise ValueError("Unable to verify pinned PR base commit")
    names = git("diff", "--name-only", "--diff-filter=AM", "-z", base, "HEAD", "--", *OVERLAYS)
    if names:
        git("restore", "--source=HEAD", "--pathspec-from-file=-", "--pathspec-file-nul", data=names)
    if has_pr_changes(base, (WORLD_INDEX,)):
        git("restore", "--source=HEAD", "--", *WORLD_BUNDLE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("capture")
    create.add_argument("--base", required=True)
    create.add_argument("destination", type=Path)
    replay = commands.add_parser("restore")
    replay.add_argument("--base", required=True)
    replay.add_argument("--world-destination", type=Path)
    replay.add_argument("--include-research", action="store_true")
    replay.add_argument("bundles", type=Path, nargs="+")
    commands.add_parser("archive-ref")
    args = parser.parse_args()
    if args.command == "capture":
        capture(args.base, args.destination)
    elif args.command == "restore":
        restore(args.base, args.bundles, args.world_destination, include_research=args.include_research)
        overlay(args.base)
    else:
        print(select_refs(("archive",))["archive"] or "")


if __name__ == "__main__":
    main()
