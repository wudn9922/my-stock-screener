"""One collector invocation shared by normal parallel jobs and the in-run retry."""
import argparse
import json
import subprocess
import sys


def command(module, market, days):
    if module == "btc":
        return ["scripts/research_btc_weekend.py"]
    if module in ("institutional", "alerts"):
        return ["scripts/build_research.py", module, "--days", days, "--budget", "600"]
    if module == "volume":
        return ["scripts/build_research.py", module, "--market", market]
    if module == "world":
        return ["scripts/build_world_assets.py"]
    if module == "sec":
        # Two 403 cooloffs (300 + 360s), inside the existing 18-minute job.
        return ["scripts/build_sec_radar.py", "--days", days, "--budget", "840"]
    raise ValueError(f"Unknown research module: {module}")


def recollect_public(modules, market, days, destination):
    # Only the SEC step may read its contact secret. Reject unknown items rather
    # than accidentally publishing an incomplete retry artifact on a future plan change.
    if (not isinstance(modules, list) or not modules or len(set(modules)) != len(modules)
            or not set(modules) <= {"volume", "alerts", "sec", "world", "btc"}):
        raise ValueError("Invalid research module plan")
    if "btc" in modules and modules != ["btc"]:
        raise ValueError("BTC weekend collection is standalone")
    for module in modules:
        if module == "btc":
            subprocess.run([sys.executable, *command(module, market, days), "--dest", destination], check=True)
        elif module != "sec":
            subprocess.run([sys.executable, *command(module, market, days)], check=True)
            subprocess.run([sys.executable, "scripts/research_publish.py", "stage", module,
                            "--dest", destination], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=("institutional", "volume", "alerts", "sec", "world", "btc", "recollect-public"))
    parser.add_argument("--market", choices=("all", "TW", "US"), default="all")
    parser.add_argument("--days", default="95")
    parser.add_argument("--modules")
    parser.add_argument("--dest")
    args = parser.parse_args()
    if args.module == "recollect-public":
        recollect_public(json.loads(args.modules), args.market, args.days, args.dest)
    else:
        cmd = command(args.module, args.market, args.days)
        if args.module == "btc":
            if not args.dest:
                parser.error("btc requires an artifact destination")
            cmd += ["--dest", args.dest]
        subprocess.run([sys.executable, *cmd], check=True)
