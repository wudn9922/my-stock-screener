"""Half-years of foreign companies already read from their own announcements (6-K).

review_spare reads one company a night, so the first pass over every half-year reporter was made by hand with the
same rules. filed_interim_receipts.json keeps the statement cells that pass proved, with the filing, table and label
of each and of its independent comparison. They go through filed_interim_evidence.project again on every run: it
fills blanks only, and a company whose currency, basis or stored figures changed since is left to the nightly step.
"""
import json
from functools import lru_cache
from pathlib import Path

import build_financials as fin
import filed_cadence_release as cadence
import filed_interim_evidence as interim
import foreign_statements as foreign


@lru_cache
def book():
    return json.loads(Path(__file__).with_name("filed_interim_receipts.json").read_text(encoding="utf-8"))


def standard_of(document):
    basis = foreign.basis_of(document)
    return basis.taxonomy if basis else None


def filled(document, entry, today):
    """The document with the proved cells it still lacks, or None."""
    if document.get("currency") != entry["currency"] or standard_of(document) != entry["taxonomy"]:
        return None
    projected, _ = interim.project(document, entry["cells"], entry["annual"], today)
    return projected if projected is not None and cadence.preserves_values(document, projected) else None


def apply(out, now, store):
    """Fills what the one-time pass proved → [company]."""
    index, done = json.loads((out / "index.json").read_text(encoding="utf-8")), []
    files = (index.get(fin.FOREIGN_COVERAGE_KEY) or {}).get("files") or {}
    for key, entry in sorted(book()["companies"].items()):
        if key not in files or files[key].get("state") == "person":
            continue
        state, document = fin.load_document(out / f"{key}.json", key)
        if state != "ok" or not fin.foreign_filer(document):
            continue
        updated = filled(document, entry, now.date().isoformat())
        if updated is not None:
            updated["generatedAt"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            store(out, index, key, updated, now.date())
            done.append(key)
    return done
