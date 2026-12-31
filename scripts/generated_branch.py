#!/usr/bin/env python3
"""Isolated, allowlisted generated-branch storage. Requires only Python and git.

The caller's checkout/index is never committed or reset. Publishing replays only
the owner's changed blobs onto each freshly fetched tip (an index-only rebase).
Same-path concurrent edits fail, except the append-only correction journal, whose
events are union-merged before each bounded, non-force retry, and the shared
full-market universe, merged per market (full scope, then newest data, wins).
"""
import argparse
import csv
from datetime import date
from contextlib import contextmanager
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kline_journal as journals
from kline_journal import merge_logs, prune_main_journal

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".github/generated-paths.json"
JOURNAL_DIR = "docs/report/"
JOURNAL = JOURNAL_DIR + journals.HEAD
UNION_JOURNALS = {JOURNAL, JOURNAL_DIR + journals.PROJECTION, JOURNAL_DIR + journals.PARTS + "/*.json.gz"}


def journal_member(path):
    return path in (JOURNAL, JOURNAL_DIR + journals.PROJECTION) or (
        path.startswith(JOURNAL_DIR) and journals.shard_path(path[len(JOURNAL_DIR):]))


def git_journal(tree):
    def lookup(name):
        entry = tree.get(JOURNAL_DIR + name)
        if not entry or entry[0] != "100644":
            raise ValueError("Invalid K-line correction log: missing or changed journal family")
        return git("cat-file", "blob", entry[1])
    raw = lookup(journals.HEAD)
    return journals.unpack(raw, lookup), json.loads(raw).get("version") == 2


def journal_patch(local, current, original):
    # Reconstruct the coherent latest tree even on a second push race; never
    # union hashes or quarantine projections independently of their evidence.
    payload, split = local
    if JOURNAL in current:
        remote, remote_split = git_journal(current)
        split |= remote_split
        if current[JOURNAL] != original.get(JOURNAL):
            payload = merge_logs(remote, payload)
            if not split:
                payload = prune_main_journal(payload)
    parts = journals.pack(payload, force=split)
    entries = {JOURNAL_DIR + name: ("100644", git("hash-object", "-w", "--stdin", data=data).decode().strip())
               for name, data in parts.items()}
    paths = entries.keys() | {p for p in current if journal_member(p)}
    return {p: entries.get(p) for p in paths if entries.get(p) != current.get(p)}

WARNINGS_LOG = "docs/report/market-warnings-log.csv"
# Written by both the daily report (main.py) and the full-market job; each keeps
# the other's markets, so a concurrent write merges per market instead of failing.
UNIVERSE = "docs/report/universe.json"
BREADTH_INPUTS = ("docs/report/breadth.json", "docs/report/breadth-us-publication.json")
BREADTH_BUNDLE = ("docs/report/breadth-us-calibration.json", "docs/report/breadth-us-history.csv",
                  "docs/report/breadth-signals.json")
RELAY = ".github/workflows/generated-pages-relay.yml"
RELAY_BODY = b"""# Storage-branch relay; implementation always comes from main.
name: Generated Pages relay
on:
  push:
    branches: [generated]
permissions:
  contents: read
  pages: write
  id-token: write
jobs:
  deploy:
    uses: wudn9922/my-stock-screener/.github/workflows/generated-pages.yml@main
"""


def git(*args, data=None, env=None):
    return subprocess.check_output(["git", *args], input=data, env=env)


def merge_universe(remote, local):
    """Per market keep the better entry: scope "full" (the full-market job) first, then
    the later asOf, then the already-published remote, matching main.py, which keeps a
    fresh full market over its own scan. Rows are remapped by field name onto one list."""
    for document in (remote, local):
        if (not isinstance(document, dict) or document.get("version") != 1
                or not isinstance(document.get("markets"), dict)
                or not isinstance(document.get("fields"), list)
                or not all(isinstance(field, str) for field in document["fields"])
                or not all(isinstance(entry, dict) and isinstance(entry.get("rows"), list)
                           for entry in document["markets"].values())):
            raise ValueError("Invalid universe.json; refusing concurrent merge")

    def rank(entry):
        return entry.get("scope") == "full", str(entry.get("asOf") or "")

    fields = list(remote["fields"]) + [field for field in local["fields"] if field not in remote["fields"]]
    markets = {}
    for market in list(remote["markets"]) + [m for m in local["markets"] if m not in remote["markets"]]:
        theirs, ours = remote["markets"].get(market), local["markets"].get(market)
        source, entry = (local, ours) if theirs is None or (ours is not None and rank(ours) > rank(theirs)) else (remote, theirs)
        position = {field: i for i, field in enumerate(source["fields"])}
        rows = [[row[position[field]] if field in position and position[field] < len(row) else None for field in fields]
                for row in entry["rows"]]
        markets[market] = {**entry, "rows": rows}
    latest = lambda key: max((str(d.get(key)) for d in (remote, local) if d.get(key)), default=None)
    return {**remote, "generatedAt": latest("generatedAt"), "reportDate": latest("reportDate"),
            "fields": fields, "markets": markets}


# A producer can read an older session from a lagging upstream (e.g. Yahoo serving
# yesterday's index on a late rerun). Never let that replace newer published data.
DATED_FIELDS = ("asOf", "reportDate")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_DATED_BYTES = 8 * 1024 * 1024


def data_dates(sha):
    """Top-level ISO data dates of a JSON blob; empty when absent, large or not JSON."""
    try:
        if int(git("cat-file", "-s", sha)) > MAX_DATED_BYTES:
            return {}
        document = json.loads(git("cat-file", "blob", sha))
    except (ValueError, subprocess.CalledProcessError):
        return {}
    if not isinstance(document, dict):
        return {}
    return {key: document[key][:10] for key in DATED_FIELDS
            if isinstance(document.get(key), str) and DATE.fullmatch(document[key][:10])}


def date_regression(old_sha, new_sha):
    old, new = data_dates(old_sha), data_dates(new_sha)
    for key in DATED_FIELDS:
        if key in old and key in new and new[key] < old[key]:
            return f"{key} {new[key]} is older than published {old[key]}"
    return None


def matches(path, patterns):
    # '*' is one path component; '**' explicitly includes descendants.
    return any(fnmatch.fnmatchcase(path, p) and
               ("**" in p or path.count("/") == p.count("/")) for p in patterns)


# Full-market files that a single-stock page would otherwise download whole.
STOCK_SLICES = {"tw-chips": "stocks", "tw-monthly-revenue": "items"}


def write_stock_slices(report):
    """Copy each full file into <name>/<3rd and 4th code digits>.json, every other field unchanged.

    Only the assembled site holds these copies; the browser (atlas/src/report/stockSlice.ts) reads the
    full file when they are missing, so an unreadable source never blocks a deployment.
    """
    count = 0
    for name, field in STOCK_SLICES.items():
        try:
            document = json.loads((report / f"{name}.json").read_text(encoding="utf-8"))
            groups = {}
            for symbol, value in document[field].items():
                if re.fullmatch(r"[0-9]{4,6}[A-Z]?\.(TW|TWO)", symbol):
                    groups.setdefault(symbol[2:4], {})[symbol] = value
            bodies = {digits: json.dumps({**document, field: stocks}, ensure_ascii=False, allow_nan=False,
                                         separators=(",", ":")).encode()
                      for digits, stocks in groups.items()}
        except FileNotFoundError:
            continue
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"::warning::No per-stock slices for {name}.json: {type(error).__name__}")
            continue
        (report / name).mkdir(exist_ok=True)
        for digits, body in bodies.items():
            (report / name / f"{digits}.json").write_bytes(body)
        count += len(bodies)
    return count


class Storage:
    def __init__(self, config=CONFIG):
        self.config = json.loads(Path(config).read_text())
        if self.config["branch"] != "generated":
            raise ValueError("Storage branch must be exactly generated")
        self.patterns = sorted({p for v in self.config["owners"].values() for p in v})
        self.append_only = self.config.get("append_only", [])
        if any(p.startswith("data/") for p in self.patterns):
            raise ValueError("Owner-retained K-line history must stay on main")
        self.state = Path(git("rev-parse", "--absolute-git-dir").decode().strip()) / "generated-state.json"

    def moved(self, path):
        return matches(path, self.patterns)

    def entries(self, ref):
        entries = {}
        for row in git("ls-tree", "-rz", ref).split(b"\0"):
            if not row:
                continue
            meta, name = row.split(b"\t", 1)
            mode, kind, sha = meta.decode().split()
            if kind != "blob" or mode not in ("100644", "100755"):
                raise ValueError("Unsupported tree entry: " + name.decode())
            entries[name.decode()] = (mode, sha)
        return entries

    def validate(self, entries):
        bad = [p for p in entries if p != RELAY and not self.moved(p)]
        if bad:
            # A run can outlive a merge that adds a generated file. Its own checkout then
            # does not know the path yet, but current main does.
            latest = self.latest_patterns()
            bad = [p for p in bad if not matches(p, latest)]
        if bad:
            raise ValueError("Records/code are forbidden on generated: " + repr(bad))
        # Accept only the exact legacy relay until it is removed on generated.
        # New seeds and ordinary publications must not recreate that workflow.
        if RELAY in entries and git("cat-file", "blob", entries[RELAY][1]) != RELAY_BODY:
            raise ValueError("Changed legacy Pages relay")

    def latest_patterns(self):
        """Paths current main allows on generated; empty when main cannot be read."""
        try:
            document = json.loads(git("show", self.fetch("main") + ":.github/generated-paths.json"))
            return [p for owned in document["owners"].values() for p in owned if not p.startswith("data/")]
        except (subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError):
            return []

    def fetch(self, branch="generated"):
        git("fetch", "--no-tags", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        return git("rev-parse", f"refs/remotes/origin/{branch}").decode().strip()

    @contextmanager
    def index(self, base=None):
        with tempfile.TemporaryDirectory(prefix="generated-index-") as folder:
            env = dict(os.environ, GIT_INDEX_FILE=folder + "/index")
            git("read-tree", base or "--empty", env=env)
            yield env

    def tree(self, entries):
        with self.index() as env:
            self.update_index(entries, env)
            return git("write-tree", env=env).decode().strip()

    @staticmethod
    def write_blobs(entries, destination, prefix=""):
        """Read blobs in one git process; avoid thousands of per-file processes."""
        ordered = sorted(entries.items())
        with tempfile.TemporaryFile() as requests, tempfile.TemporaryFile() as responses:
            requests.write(b"".join(e[1].encode() + b"\n" for _, e in ordered))
            requests.seek(0)
            subprocess.run(["git", "cat-file", "--batch"], stdin=requests,
                           stdout=responses, check=True)
            responses.seek(0)
            for path, (mode, expected) in ordered:
                sha, kind, size = responses.readline().decode().split()
                assert sha == expected and kind == "blob"
                body = responses.read(int(size))
                assert responses.read(1) == b"\n"
                target = Path(destination) / path.removeprefix(prefix)
                if target.is_symlink():
                    raise ValueError("Refusing symlink: " + str(target))
                if target.is_file() and target.read_bytes() == body:
                    if target.stat().st_mode & 0o777 != int(mode, 8) & 0o777:
                        target.chmod(int(mode, 8) & 0o777)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
                target.chmod(int(mode, 8) & 0o777)

    @staticmethod
    def update_index(entries, env):
        rows = []
        for path, entry in sorted(entries.items()):
            mode, sha = entry or ("0", "0" * 40)
            rows.append(f"{mode} {sha}\t{path}".encode() + b"\0")
        git("update-index", "-z", "--index-info", data=b"".join(rows), env=env)

    @staticmethod
    def commit(tree, message, parent=None):
        env = dict(os.environ)
        for role in ("AUTHOR", "COMMITTER"):
            env.setdefault(f"GIT_{role}_NAME", "github-actions[bot]")
            env.setdefault(f"GIT_{role}_EMAIL", "github-actions[bot]@users.noreply.github.com")
        return git("commit-tree", tree, *(["-p", parent] if parent else []),
                   data=(message + "\n").encode(), env=env).decode().strip()

    def seed(self, ref):
        source = self.entries(ref)
        entries = {p: e for p, e in source.items() if self.moved(p)}
        self.validate(entries)
        if not any(p.startswith("docs/atlas/") for p in entries) or "docs/report/latest.json" not in entries:
            raise ValueError("Seed must contain current outputs, not an empty checkout")
        commit = self.commit(self.tree(entries), f"Seed generated outputs from {ref}")
        # Prove every selected blob/mode exists before exposing the orphan commit.
        assert self.entries(commit) == entries
        return commit

    def restore(self, ref=None):
        ref = ref or self.fetch()
        entries = self.entries(ref)
        self.validate(entries)
        # Remove stale main copies, including files deleted on generated.
        paths = set(git("ls-files", "-z", "--", "docs", "data").decode().split("\0"))
        for folder in (Path("docs"), Path("data")):
            if folder.exists():
                paths.update(p.as_posix() for p in folder.rglob("*") if p.is_file())
        for path in paths:
            if matches(path, self.append_only) and Path(path).exists():
                if path not in entries or git("hash-object", "--", path).decode().strip() != entries[path][1]:
                    raise ValueError("Refusing to delete or rewrite an archived snapshot: " + path)
        for path in paths:
            if self.moved(path) and path not in entries:
                Path(path).unlink(missing_ok=True)
        self.write_blobs({p: e for p, e in entries.items() if p != RELAY}, ".")
        self.state.write_text(json.dumps({"generated": ref, "main": git("rev-parse", "HEAD").decode().strip()}))
        print(f"Restored generated inputs at {ref}")

    def changed(self, base, patterns, *, sources=None):
        old = {p: e for p, e in self.entries(base).items() if matches(p, patterns)}
        paths = set(old)
        for pattern in patterns:
            glob = pattern + "/*" if pattern.endswith("**") else pattern
            paths.update(p.as_posix() for p in Path(".").glob(glob) if p.is_file())
        sources = sources or {}
        paths.update(path for path in sources if matches(path, patterns))
        new = {}
        for path in paths:
            file = sources.get(path, Path(path))
            if file.is_symlink():
                raise ValueError("Refusing symlink: " + path)
            if file.is_file():
                sha = git("hash-object", "-w", "--", str(file)).decode().strip()
                new[path] = ("100755" if file.stat().st_mode & 0o111 else "100644", sha)
        return {p: new.get(p) for p in old.keys() | new.keys() if old.get(p) != new.get(p)}, old

    def publish_one(self, branch, base, patterns, message, *, fixed_paths=(), sources=None):
        delta, original = self.changed(base, patterns, sources=sources)
        baseline = self.entries(base) if fixed_paths else {}
        if WARNINGS_LOG in delta:
            # Other producers also run a copied standalone helper. They do not
            # need this new standard-library-only dependency unless publishing it.
            import market_warnings_log as warnings_log
        for path, entry in delta.items():
            if branch == "generated" and path in ("docs/report/index-turnover/twse.json", "docs/report/index-turnover/tpex.json"):
                if __package__:
                    from .index_turnover_schema import require_extension
                else:
                    from index_turnover_schema import require_extension
                if entry is None or entry[0] != "100644":
                    raise ValueError("Refusing to remove official index turnover")
                old = json.loads(git("cat-file", "blob", original[path][1])) if path in original else None
                require_extension(Path(path).stem, old, json.loads(git("cat-file", "blob", entry[1])))
            if path == WARNINGS_LOG:
                if entry is None:
                    raise ValueError("Forward market warnings log is append-only")
                baseline = git("cat-file", "blob", original[path][1]) if path in original else b""
                warnings_log.require_append(baseline, git("cat-file", "blob", entry[1]))
            if branch == "main" and matches(path, ["data/*.csv", "data/world/*.csv", "docs/report/financials/**"]) and entry is None:
                raise ValueError("Refusing to delete owner-retained K-line history: " + path)
            if matches(path, self.append_only) and (entry is None or path in original):
                raise ValueError("Archived snapshots are append-only: " + path)
        if branch == "generated" or fixed_paths:
            for path in sorted(delta):
                entry = delta[path]
                if path == UNIVERSE or not path.endswith(".json") or entry is None or path not in original:
                    continue
                reason = date_regression(original[path][1], entry[1])
                if reason:
                    if fixed_paths:
                        raise ValueError("Refusing a partial breadth calibration switch: " + reason)
                    print(f"::warning::Kept published {path}: {reason}")
                    del delta[path]
        family = None
        if branch == "main" and any(journal_member(p) for p in delta):
            if not delta.get(JOURNAL):
                raise ValueError("Invalid K-line correction log: journal deletion or unbound part")
            # The local artifact set was read relative to this exact base, not the newest remote.
            family = git_journal({**original, **delta})
            delta = {p: v for p, v in delta.items() if not journal_member(p)}
        if not delta and family is None:
            print(f"No {branch} changes")
            return False
        for attempt in range(5):
            head = self.fetch(branch)
            current = self.entries(head)
            if branch == "generated":
                self.validate(current)
            if fixed_paths and any(current.get(path) != baseline.get(path) for path in fixed_paths):
                raise ValueError("Breadth input or calibration bundle changed; no rollout outputs were published")
            conflicts = [p for p, e in delta.items()
                         if current.get(p) != original.get(p) and current.get(p) != e]
            if conflicts:
                # Only the append-only journal (main) and the per-market universe
                # (generated) merge. Deletion, mode changes and all other conflicts
                # remain fail-closed.
                mergeable = {WARNINGS_LOG} if branch == "main" else {UNIVERSE} if branch == "generated" else set()
                if any(
                    p not in mergeable or not current.get(p) or not delta[p]
                    or current[p][0] != "100644" or delta[p][0] != "100644"
                    for p in conflicts
                ):
                    raise ValueError("Concurrent same-path change; rerun producer: " + repr(conflicts))
                for path in conflicts:
                    if path == WARNINGS_LOG:
                        remote = git("cat-file", "blob", current[path][1])
                        local = git("cat-file", "blob", delta[path][1])
                        baseline = git("cat-file", "blob", original[path][1]) if path in original else b""
                        warnings_log.require_append(baseline, remote)
                        body = warnings_log.merge(remote, local)
                        delta[path] = ("100644", git("hash-object", "-w", "--stdin", data=body).decode().strip())
                        original[path] = current[path]
                        continue
                    remote = json.loads(git("cat-file", "blob", current[path][1]))
                    local = json.loads(git("cat-file", "blob", delta[path][1]))
                    merged = merge_universe(remote, local)
                    body = json.dumps(merged, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
                    label = "full-market universe per market"
                    delta[path] = ("100644", git("hash-object", "-w", "--stdin", data=body).decode().strip())
                    original[path] = current[path]
                    print(f"Merged concurrent {label} on attempt {attempt + 1}: {path}")
            with self.index(head) as env:
                changes = delta if family is None else {**delta, **journal_patch(family, current, original)}
                self.update_index(changes, env)
                tree = git("write-tree", env=env).decode().strip()
            if tree == git("rev-parse", head + "^{tree}").decode().strip():
                return head
            commit = self.commit(tree, message, head)
            result = subprocess.run(["git", "push", "origin", f"{commit}:refs/heads/{branch}"], check=False)
            if result.returncode == 0:
                return commit
            # Fetch and replay this exact owner's patch on the new parent, including
            # after a concurrent daily squash. Never force a producer push.
            time.sleep(attempt + 1)
        raise RuntimeError(f"Push to {branch} failed after five fetch/rebase retries")

    def publish(self, owner, *, exclude_paths=()):
        patterns = self.config["owners"][owner]
        excluded = set(exclude_paths)
        if any(path not in patterns or any(part in path for part in "*?[") for path in excluded):
            raise ValueError("Only literal generated paths explicitly owned by this publisher may be excluded")
        patterns = [pattern for pattern in patterns if pattern not in excluded]
        if any(matches(path, patterns) for path in excluded):
            raise ValueError("An excluded generated path is still covered by another owner pattern")
        state = json.loads(self.state.read_text())  # no restore => fail closed
        # Publish durable K-line / financial records first; never put them on generated.
        records = self.config["records"].get(owner, [])
        if records:
            self.publish_one("main", state["main"], records, f"Update {owner} records")
        # Budget reservations publish repeatedly in one restored checkout. Only
        # advance this owner's base, never the base of uncommitted report outputs.
        budget_owner = owner == "conservativePeAiBudget"
        base = state.get(owner, state["generated"]) if budget_owner else state["generated"]
        tip = self.publish_one("generated", base, patterns,
                               f"Regenerate {owner} outputs")
        if budget_owner and tip:
            state[owner] = tip
            temporary = self.state.with_suffix(".tmp")
            temporary.write_text(json.dumps(state))
            temporary.replace(self.state)

    def publish_breadth_daily(self, staged, *, main_base=None):
        """Atomically publish the daily pair without altering other Universe outputs."""
        if not all(path in self.config["owners"]["universe"] for path in BREADTH_BUNDLE):
            raise ValueError("Unexpected breadth owner mapping")
        if main_base is not None and not re.fullmatch(r"[0-9a-f]{40}", main_base):
            raise ValueError("Invalid breadth daily main base")
        branch = "main" if main_base is not None else "generated"
        base = main_base if main_base is not None else json.loads(self.state.read_text())["generated"]
        cal, history, signals = BREADTH_BUNDLE
        stage = Path(staged)
        if stage.is_symlink():
            raise ValueError("Refusing a linked daily breadth stage")
        sources = {name: stage / Path(name).name for name in (history, signals)}
        entries = self.entries(base)
        for file in sources.values():
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("Incomplete staged daily breadth pair")
        if cal in entries:
            calibration = json.loads(git("cat-file", "blob", entries[cal][1]))
        else:
            # First bootstrap is bundled, not published alone if the build fails.
            bootstrap = ROOT / "scripts/breadth_signals/bootstrap" / Path(cal).name
            calibration = json.loads(bootstrap.read_bytes())
            sources[cal] = bootstrap
        payload = json.loads(sources[signals].read_bytes())
        us = payload["markets"]["us"]
        receipt = us["calibration"]
        day = date.fromisoformat(us["asOf"])
        history_bytes = sources[history].read_bytes()
        rows = csv.DictReader(history_bytes.decode("utf-8").splitlines())
        last_day = None
        for row in rows:
            last_day = row.get("date")
        if (last_day != day.isoformat()
                or receipt.get("historySha256") != hashlib.sha256(history_bytes).hexdigest()
                or receipt.get("liquidityRule") != calibration.get("liquidityRule")
                or receipt.get("generatedAt") != calibration.get("generatedAt")):
            raise ValueError("Staged daily breadth pair differs from its calibration or history receipt")
        if signals in entries:
            prior = json.loads(git("cat-file", "blob", entries[signals][1]))
            prior_day = (prior.get("markets") or {}).get("us", {}).get("asOf")
            if prior_day is not None and date.fromisoformat(prior_day) > day:
                raise ValueError("Refusing a partial breadth regression to an earlier US trading day")
        output_paths = tuple(sources)
        return self.publish_one(branch, base, output_paths, "Publish paired US breadth history and signals",
                                fixed_paths=BREADTH_BUNDLE, sources=sources)

    def publish_breadth_rollout(self):
        """The automatic switch may publish only its complete US breadth bundle."""
        owner_paths = self.config["owners"]["universe"]
        if not all(path in owner_paths and Path(path).is_file() for path in (*BREADTH_INPUTS, *BREADTH_BUNDLE)):
            raise ValueError("Missing required breadth rollout input or output")
        base = json.loads(self.state.read_text())["generated"]
        entries = self.entries(base)
        if any(path not in entries or git("hash-object", "--", path).decode().strip() != entries[path][1]
               for path in BREADTH_INPUTS):
            raise ValueError("Local breadth inputs differ from the restored generated snapshot")
        return self.publish_one("generated", base, BREADTH_BUNDLE, "Switch US breadth calibration and signals",
                                fixed_paths=(*BREADTH_INPUTS, *BREADTH_BUNDLE))

    def squash(self):
        for attempt in range(5):
            head = self.fetch()
            self.validate(self.entries(head))
            tree = git("rev-parse", head + "^{tree}").decode().strip()
            commit = self.commit(tree, "Daily generated snapshot (current tree unchanged)")
            assert git("rev-parse", commit + "^{tree}").decode().strip() == tree
            result = subprocess.run(["git", "push", f"--force-with-lease=refs/heads/generated:{head}",
                                     "origin", f"{commit}:refs/heads/generated"], check=False)
            if result.returncode == 0:
                return
            time.sleep(attempt + 1)
        raise RuntimeError("Squash lost its lease five times; no other branch was touched")

    def rollback_branch(self, name):
        if not name.startswith("rollback/generated-"):
            raise ValueError("Rollback branch must start with rollback/generated-")
        main = self.fetch("main")
        generated = self.fetch()
        overlay = self.entries(generated)
        self.validate(overlay)
        entries = {p: e for p, e in self.entries(main).items() if not self.moved(p)}
        entries.update({p: e for p, e in overlay.items() if p != RELAY})
        commit = self.commit(self.tree(entries), "Restore latest generated outputs for branch Pages rollback", main)
        # Create a reviewable local branch only. No production ref is updated.
        git("update-ref", f"refs/heads/{name}", commit, "0" * 40)
        print(f"Created local {name} at {commit}; push it and open a rollback PR")
        return commit

    def assemble(self, main, generated, dest):
        from rankings import write_rankings  # Not at the top: q4-8k runs this file without its other neighbours.
        dest = Path(dest).resolve()
        if dest.exists():
            raise ValueError("Assembly destination must not exist")
        entries = {p: e for p, e in self.entries(main).items() if p.startswith("docs/")}
        if generated:
            overlay = self.entries(generated)
            self.validate(overlay)
            entries = {p: e for p, e in entries.items() if not self.moved(p)}
            entries.update({p: e for p, e in overlay.items() if p.startswith("docs/")})
        dest.mkdir(parents=True)
        self.write_blobs(entries, dest, "docs/")
        derived = write_stock_slices(dest / "report") + write_rankings(dest / "report")
        size = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
        if size >= 1_000_000_000:
            raise ValueError(f"Pages artifact {size} bytes exceeds the 1 GB limit")
        report = f"Pages: {len(entries) + derived} files, {size:,} bytes ({size / 2**20:.2f} MiB); limit 1,000,000,000 bytes"
        print(report)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
                f.write(report + "\n")
        return entries


def digest_tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(folder).rglob("*") if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    sub = parser.add_subparsers(dest="action", required=True)
    seed = sub.add_parser("seed")
    seed.add_argument("--ref", default="origin/main")
    seed.add_argument("--push", action="store_true")
    sub.add_parser("restore")
    publish = sub.add_parser("publish")
    publish.add_argument("owner")
    publish.add_argument("--exclude-path", action="append", default=[],
                         help="Keep a literal generated path already owned by this publisher unchanged")
    daily_breadth = sub.add_parser("publish-breadth-daily")
    daily_breadth.add_argument("--staged", type=Path, required=True)
    daily_breadth.add_argument("--main-base")
    sub.add_parser("publish-breadth-rollout")
    sub.add_parser("squash")
    rollback = sub.add_parser("rollback-branch")
    rollback.add_argument("--branch", required=True)
    assemble = sub.add_parser("assemble")
    assemble.add_argument("--main", default="origin/main")
    assemble.add_argument("--generated")
    assemble.add_argument("--dest", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--ref", default="origin/main")
    verify.add_argument("--dest", type=Path)
    args = parser.parse_args()
    store = Storage(args.config)
    if args.action in ("restore", "publish", "publish-breadth-rollout", "squash") and os.environ.get("GENERATED_BRANCH_MODE") != "1":
        print("GENERATED_BRANCH_MODE is not 1; legacy behavior remains active")
        return
    if args.action == "publish-breadth-daily":
        if (args.main_base is None) != (os.environ.get("GENERATED_BRANCH_MODE") == "1"):
            raise ValueError("Daily breadth destination conflicts with generated storage mode")
        store.publish_breadth_daily(args.staged, main_base=args.main_base)
    elif args.action == "seed":
        if args.push:
            store.fetch("main")
            if args.ref != "origin/main":
                raise ValueError("Remote seeding must use freshly fetched origin/main")
        commit = store.seed(args.ref)
        print("Verified orphan seed: " + commit)
        if args.push:
            # Empty expected value means create-only; never overwrite an existing branch.
            git("push", "--force-with-lease=refs/heads/generated:", "origin", f"{commit}:refs/heads/generated")
    elif args.action == "restore":
        store.restore()
    elif args.action == "publish":
        store.publish(args.owner, exclude_paths=args.exclude_path)
    elif args.action == "publish-breadth-rollout":
        store.publish_breadth_rollout()
    elif args.action == "squash":
        store.squash()
    elif args.action == "rollback-branch":
        store.rollback_branch(args.branch)
    elif args.action == "assemble":
        store.assemble(args.main, args.generated, args.dest)
    elif args.action == "verify":
        with tempfile.TemporaryDirectory(prefix="verify-pages-") as temp:
            baseline = Path(temp) / "main"
            assembled = args.dest or Path(temp) / "assembled"
            seed = store.seed(args.ref)
            store.assemble(args.ref, None, baseline)
            store.assemble(args.ref, seed, assembled)
            assert digest_tree(baseline) == digest_tree(assembled), "Pages bytes/paths differ"
            print("PASS: seeded overlay is byte-identical to main docs/ (all paths + SHA-256)")


if __name__ == "__main__":
    main()
