"""Read-only CI fixture setup: find the immutable main records named by a restored index."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def resolve(checkout, index, destination, main_sha=None, base_sha=None):
    # Only use paths from the retained checkout, never a filename or command from the JSON.
    paths = sorted(p for p in checkout.glob("*.csv") if re.fullmatch(r"(?:CMD|FX)-[A-Z0-9]+", p.stem))
    if not paths or index["version"] != 1:
        raise ValueError("Missing retained world instruments or invalid world index")
    hashes = {}
    for path in paths:
        entries = [s for s in index["series"].values() if s.get("symbol") == path.stem]
        if len(entries) != 1 or not re.fullmatch(r"[0-9a-f]{64}", entries[0].get("csvSha256") or ""):
            raise ValueError(f"Missing or ambiguous world record digest for {path.stem}")
        hashes[path.name] = entries[0]["csvSha256"]

    if main_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", main_sha):
        raise ValueError("Expected a pinned main SHA")
    if base_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", base_sha):
        raise ValueError("Expected a pinned PR base SHA")
    # The PR base is independently pinned and already fetched. If its CSVs
    # and checkout both match the generated hashes, history depth is irrelevant.
    if all(hashlib.sha256(path.read_bytes()).hexdigest() == hashes[path.name] for path in paths):
        if base_sha is None and main_sha is None:
            print("Matched restored world index to the retained checkout")
            return None  # Standalone tests need no Git provenance.
        if base_sha is not None and all(
            hashlib.sha256(git("show", f"{base_sha}:data/world/{path.name}")).hexdigest() == hashes[path.name]
            for path in paths
        ):
            print(f"Matched restored world index to retained PR base {base_sha}")
            return base_sha

    # Capture normally fetched the PR base already. Reuse that exact object
    # when it is the pinned main tip instead of fetching the same data twice.
    if main_sha is not None and subprocess.run(
        ["git", "cat-file", "-e", main_sha + "^{commit}"], stderr=subprocess.DEVNULL,
    ).returncode == 0:
        pin = git("rev-parse", "--verify", main_sha + "^{commit}").decode().strip()
    else:
        git("fetch", "--no-tags", "--depth=1", "origin", main_sha or "main")
        pin = git("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip()
    if main_sha is not None and pin != main_sha:
        raise ValueError("Fetched main does not match the pinned SHA")

    def try_commit(commit):
        records = {}
        for path in paths:
            result = subprocess.run(["git", "show", f"{commit}:data/world/{path.name}"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if result.returncode or hashlib.sha256(result.stdout).hexdigest() != hashes[path.name]:
                return False
            records[path.name] = result.stdout
        # A PR checkout with identical inputs is useful to the test, but its
        # synthetic merge commit is not a public main provenance source.
        if any(path.read_bytes() != records[path.name] for path in paths):
            destination.mkdir(parents=True, exist_ok=False)
            for name, body in records.items():
                (destination / name).write_bytes(body)
        print(f"Matched restored world index to retained records at {commit}")
        return True

    if try_commit(pin):
        return pin
    # A newer collection may have advanced main again. Never switch to an unpinned tip
    # or mix revisions. Bound history and fail closed if the index cannot be proven.
    git("fetch", "--no-tags", "--depth=64", "origin", pin)
    for commit in git("log", "--first-parent", "--format=%H", "-n", "8", pin, "--", "data/world").decode().splitlines():
        if commit != pin and try_commit(commit):
            return commit
    raise ValueError(f"No retained world record bundle matching world-assets.json at or before {pin}")


if __name__ == "__main__":
    resolve(Path("data/world"), json.loads(Path("docs/report/research/world-assets.json").read_bytes()),
            Path(sys.argv[1]))
