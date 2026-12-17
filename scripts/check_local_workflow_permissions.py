"""Catch reusable-workflow permission escalation before GitHub rejects startup."""
from pathlib import Path

import yaml


SCOPES = {"none": 0, "read": 1, "write": 2}
ALL = {"read-all": 1, "write-all": 2}
LOCAL = "./.github/workflows/"


def access(permissions, key):
    if isinstance(permissions, dict):
        return SCOPES.get(permissions.get(key, "none"), 0)
    # No explicit limit: repository defaults vary. Require a declaration at
    # the caller when the callee declares any positive scope.
    return ALL.get(permissions, 0)


def required(workflow):
    keys = set()
    all_scope = 0
    effective = [j.get("permissions", workflow.get("permissions")) for j in workflow.get("jobs", {}).values()]
    for p in effective:
        if isinstance(p, dict):
            keys.update(p)
        else:
            all_scope = max(all_scope, ALL.get(p, 0))
    return {key: max(access(p, key) for p in effective) for key in keys}, all_scope


def mismatches(workflows):
    result = []
    for file, workflow in sorted(workflows.items()):
        for job, goal in sorted(workflow.get("jobs", {}).items()):
            uses = goal.get("uses", "")
            if not isinstance(uses, str) or not uses.startswith(LOCAL):
                continue
            target = uses.removeprefix(LOCAL)
            if target not in workflows:
                result.append(f"{file}/{job}: unknown local workflow {target}")
                continue
            caller = goal.get("permissions", workflow.get("permissions"))
            needed, wide = required(workflows[target])
            if wide and (isinstance(caller, dict) or ALL.get(caller, 0) < wide):
                result.append(f"{file}/{job}: {target} requires {'read-all' if wide == 1 else 'write-all'}")
            for key, minimum in sorted(needed.items()):
                if access(caller, key) < minimum:
                    result.append(f"{file}/{job}: {target} requires {key}: {['none','read','write'][minimum]}")
    return result


def main():
    folder = Path(__file__).resolve().parents[1] / ".github/workflows"
    workflows = {
        path.name: yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in folder.iterdir() if path.suffix in {".yml", ".yaml"}
    }
    problems = mismatches(workflows)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
