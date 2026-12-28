"""Handoff public timestamps only; snapshots from running/unfinished VMs are not live locks."""
import json
import math
import os
from pathlib import Path
import shutil
import sys

LANES = ("archives", "ipo", "pe", "pe-fill")


def read(path):
    if not path.exists():
        return 0
    value = json.loads(path.read_text())["cooldownUntil"]
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid SEC deadline")
    return value


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cooldownUntil": value}) + "\n")


def handoff(operation, lane, workspace, scratch):
    if lane not in LANES:
        raise ValueError("unknown SEC collector lane")
    state = workspace / ".cache/sec-edgar-cooldown.json"
    saved = workspace / ".cache/sec-holds"
    previous = scratch / "atlas-sec-before-restore.json"
    initial = scratch / "atlas-sec-prepared.json"
    if operation == "remember":
        if state.is_file():
            shutil.copyfile(state, previous)
        return False
    if operation == "start":
        try:
            until = max(read(p) for p in [state, previous, *(saved / (name + ".json") for name in LANES)])
        except (OSError, ValueError, KeyError, TypeError):
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text('{"checkpointUnreadable":true}\n')
            print("SEC checkpoint unreadable; suspend SEC only, do not publish this marker")
            return False
        write(state, until)
        write(initial, until)
        return False
    if operation != "finish":
        raise ValueError("unknown SEC checkpoint operation")
    if not initial.is_file() or not state.is_file():
        return False
    until = read(state)
    if until <= read(initial):
        return False
    write(saved / (lane + ".json"), until)
    return True


if __name__ == "__main__":
    op, lane = sys.argv[1:3]
    workspace = Path(os.environ["GITHUB_WORKSPACE"])
    updated = handoff(op, lane, workspace, Path(os.environ["RUNNER_TEMP"]))
    if op == "start":
        with Path(os.environ["GITHUB_ENV"]).open("a") as env:
            print("ATLAS_SEC_STATE=" + str(workspace / ".cache/sec-edgar-cooldown.json"), file=env)
            print("ATLAS_SEC_LANE=" + lane, file=env)
    if op == "finish":
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            print("changed=" + str(updated).lower(), file=output)
