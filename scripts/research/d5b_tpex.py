"""Download historical TPEx issuance observations on quarter ends."""

import json
import subprocess
import sys
import time
from pathlib import Path
from d5b_inputs import save


def fetch(archive, directory):
    directory.mkdir(exist_ok=True)
    dates = {}
    for file in sorted((archive / "tw/^TWII").glob("*.csv")):
        for line in file.read_text().splitlines()[1:]:
            dates[line[:7]] = line[:10]
    rows = []
    for month, day in dates.items():
        if month[-2:] not in ("03", "06", "09", "12") or day > "2026-09-30":
            continue
        path = directory / (day + ".json")
        if not path.exists():
            url = (
                "https://www.tpex.org.tw/www/zh-tw/insti/qfii?type=Daily&date="
                + day.replace("-", "/")
                + "&id=&response=json"
            )
            subprocess.run(
                ["curl", "-fsSL", "--max-time", "40", "--retry", "2", url, "-o", path],
                check=True,
            )
            time.sleep(2)
        item = json.loads(path.read_text())["tables"][0]
        assert item["date"] == str(int(day[:4]) - 1911) + day[4:].replace("-", "/")
        assert "發行股數" in item["fields"][3]
        for row in item["data"]:
            shares = row[3].replace(",", "")
            if shares.isdigit() and int(shares) > 0:
                rows.append((day, row[1] + ".TWO", shares))
        print(day, len(rows), flush=True)
    save("d5b_tpex.csv.gz", "date symbol shares", rows)


if __name__ == "__main__":
    fetch(Path(sys.argv[1]), Path(sys.argv[2]))
