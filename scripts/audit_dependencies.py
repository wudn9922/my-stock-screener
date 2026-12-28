"""Inventory all tracked requirements and the Atlas production npm lockfile.

pip-audit's PyPI response does not expose a uniform severity rating. Fail on
any Python finding unless it matches the documented, temporary exception below.
npm audit enforces its high threshold. A scanner/transport failure is always
an error, including in the one-off baseline inventory.
"""
import argparse
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# https://github.com/advisories/GHSA-rr9w-vmjp-9cg9 : Pillow ImageMath.
# statement_sync only extracts PDF text and word positions; it does not use
# image arithmetic. Reassess on the first fixed version or this UTC date.
PILLOW_REVIEW_ON = date(2027, 2, 26)


def deferred_statement_finding(path, finding, today):
    package, version, advisory, fixes = finding
    return (path == "statement_sync/requirements.txt"
            and (package, version, advisory) == ("pillow", "13.0.0", "GHSA-rr9w-vmjp-9cg9")
            and fixes == [] and today < PILLOW_REVIEW_ON)


def audit_json(command, cwd):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Audit returned no valid JSON: {command}") from exc
    if result.returncode not in (0, 1) or not isinstance(data, dict) or "error" in data:
        raise RuntimeError(f"Audit execution failed: {command}; exit {result.returncode}")
    return data, result.returncode


def python_findings(data):
    if not isinstance(data.get("dependencies"), list):
        raise ValueError("pip-audit returned no dependencies")
    findings = []
    for dep in data["dependencies"]:
        if dep.get("skip_reason"):
            raise ValueError(f"Unable to audit {dep['name']}: {dep['skip_reason']}")
        for vuln in dep["vulns"]:
            findings.append((dep["name"], dep["version"], vuln["id"], vuln.get("fix_versions")))
    return findings


def npm_findings(data):
    if not isinstance(data.get("vulnerabilities"), dict):
        raise ValueError("npm audit returned no vulnerability inventory")
    return [(name, entry["severity"], entry.get("via", []), entry.get("fixAvailable"))
            for name, entry in data["vulnerabilities"].items()]


def main(argv=None, *, today=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-only", action="store_true", help="One-off inventory; still fails on scanner errors")
    args = parser.parse_args(argv)
    today = today or datetime.now(UTC).date()
    paths = subprocess.check_output(["git", "ls-files", "-z", "*requirements*.txt"], cwd=ROOT).decode().split("\0")
    failed = False
    errors = False
    for path in sorted(filter(None, paths)):
        try:
            data, code = audit_json([sys.executable, "-m", "pip_audit", "-r", path, "--format", "json", "--progress-spinner", "off"], ROOT)
            findings = python_findings(data)
            if code == 1 and not findings:
                raise ValueError("pip-audit failed without findings")
            print(f"PYTHON AUDIT {path}: {json.dumps(findings, ensure_ascii=False)}", flush=True)
            for finding in findings:
                if deferred_statement_finding(path, finding, today):
                    print(f"DEFERRED {path}: {finding[2]} (no listed fix; review by {PILLOW_REVIEW_ON} UTC)", flush=True)
                else:
                    failed = True
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            errors = True
            print(f"PYTHON AUDIT ERROR {path}: {exc}", file=sys.stderr, flush=True)
    try:
        data, code = audit_json(["npm", "audit", "--omit=dev", "--audit-level=high", "--json"], ROOT / "atlas")
        findings = npm_findings(data)
        print(f"NPM AUDIT: {json.dumps(findings, ensure_ascii=False)}", flush=True)
        high = any(severity in ("high", "critical") for _, severity, _, _ in findings)
        if code == 1 and not high:
            raise ValueError("npm audit failed without high/critical findings")
        failed |= high
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        errors = True
        print(f"NPM AUDIT ERROR: {exc}", file=sys.stderr, flush=True)
    return int(errors or (failed and not args.report_only))


if __name__ == "__main__":
    sys.exit(main())
