"""Reproduce the accession-to-caption index without copying any financial amounts.

Pass the JSONL audit from review_interest.py followed by SEC Financial Statement
Data Sets quarterly ZIPs or their pre.txt files. No network, not run by CI or the
nightly job. The same XBRL tag can mean different things even for one issuer.
"""
import argparse
from collections import defaultdict
from io import TextIOWrapper
import json
from pathlib import Path
import re
from zipfile import ZipFile

from interest_expense import GROSS


def collect(audit, paths):
    wanted = {(json.loads(line).get("evidence") or {}).get("accn") for line in audit}
    labels = defaultdict(set)

    def read(rows):
        for line in rows:
            fields = line.rstrip("\r\n").split("\t")
            if len(fields) < 10 or fields[0] not in wanted or fields[3] != "IS" or fields[6] != GROSS:
                continue
            if fields[7].startswith("us-gaap/") and fields[8].strip():
                # Some captions contain a long parenthesis with dollar amounts.
                label = re.sub(r"[$\d][\d., ]*", "… ", fields[8]).strip()
                labels[fields[0]].add((" ".join(label.split()), fields[9].strip()))

    for path in paths:
        if path.suffix == ".zip":
            with ZipFile(path) as archive, archive.open("pre.txt") as rows:
                read(TextIOWrapper(rows, encoding="utf-8", errors="replace"))
        else:
            with path.open(encoding="utf-8", errors="replace") as rows:
                read(rows)
    return {key: [list(pair) for pair in sorted(labels[key])] for key in sorted(labels)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("inputs", type=Path, nargs="+")
    args = parser.parse_args()
    with args.audit.open(encoding="utf-8") as audit:
        captions = collect(audit, args.inputs)
    print("{")
    print(",\n".join(f'  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}' for k, v in captions.items()))
    print("}")
