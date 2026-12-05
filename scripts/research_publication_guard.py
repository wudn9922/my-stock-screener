"""Fail closed on git errors; never install artifacts built by a superseded implementation."""
import os
import subprocess
import sys

IMPLEMENTATION = (
    "scripts/*research*.py", "scripts/research_publish_current.sh", "kline_integrity.py", "scripts/kline_journal.py",
    "scripts/build_sec_radar.py", "scripts/build_world_assets.py", "atlas/src/report/research*.ts",
    ".github/workflows/research-data.yml", ".github/generated-paths.json", "scripts/generated_branch.py",
    # Publish against the same direct requirements and shared bounds as the collector.
    "requirements.research-*.txt", "requirements.txt",
)


def main():
    # diff --quiet distinguishes changes (1) from missing SHAs / git failures (>1).
    code = subprocess.run(["git", "diff", "--quiet", os.environ["SOURCE_SHA"], "origin/main",
                           "--", *IMPLEMENTATION]).returncode
    if code == 0:
        return 0
    if code != 1:
        raise RuntimeError(f"Cannot compare research implementations (git status {code})")
    if os.environ["ALLOW_RECOLLECT"] != "true":
        raise RuntimeError("Research implementation changed; cannot recollect again or mask a failed collector.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        print("recollect=true", file=stream)
    print("::warning::Research implementation changed. Discarding stale artifacts; recollecting once on latest main.")
    # This special status tells the caller to exit WITHOUT overlay/publish.
    return 75


if __name__ == "__main__":
    sys.exit(main())
