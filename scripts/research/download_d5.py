"""Fetch public regulator archives once, outside the repository."""

import argparse
import subprocess
import time
from pathlib import Path


def fetch(path, url):
    if path.exists():
        return
    tmp = path.with_suffix(".part")
    subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", tmp, url], check=True)
    if tmp.stat().st_size < 10000:
        raise ValueError(url)
    tmp.replace(path)
    print(path, flush=True)
    time.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    for i in range(23):
        name = f"{2021+i//4}q{i%4+1}.zip"
        fetch(
            args.directory / name,
            "https://www.sec.gov/files/dera/data/financial-statement-data-sets/" + name,
        )
