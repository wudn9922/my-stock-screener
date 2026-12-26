"""Preview which models the daily AA ranking would use. No model requests, no keys but AA's.

Reads the AA free API (one to a few requests), and the public OpenRouter and
OrcaRouter model catalogs, then writes which free model each route would use.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import build_conservative_pe as pe  # noqa: E402
from scripts import conservative_pe_aa as aa  # noqa: E402
from scripts import conservative_pe_catalog as catalog  # noqa: E402


def present(env, name):
    return "set" if env.get(name) == "1" else "not set"


def score_text(value):
    return "unrated" if value is None else f"{value:g}"


def preview(session, env, openrouter_rows, orca_rows):
    ranking = aa.fetch(session, env.get("ARTIFICIAL_ANALYSIS_API_KEY"))
    lines = ["## AA model preview (no model requests)", ""]
    sandbase = f"| {pe.SANDBASE_ROUTE} | free catalog checked at runtime | - | {present(env, 'SANDBASE_PRESENT')} |"
    if not ranking:
        lines += ["| Route | Model | AA index | Key |", "|---|---|---:|---|", sandbase, ""]
        lines.append(f"AA ranking: {ranking.status}. Without it only the 30-day refresh runs and no free route is added.")
        return "\n".join(lines) + "\n"
    rows = {row["id"]: row for row in pe.load_providers()}
    lines += [f"AA ranking: {len(ranking.entries)} models, index {ranking.version or '-'}", "",
              "| Route | Model | AA index | Key |", "|---|---|---:|---|"]
    for key, row in rows.items():
        lines.append(f"| {key} | {row['model']} | {score_text(ranking.score(row['model'], aa.provider_effort(row)))} | - |")
    picks = {}
    if openrouter_rows is None:
        lines.append(f"| {pe.AA_ROUTE} | catalog unavailable | - | {present(env, 'OPENROUTER_PRESENT')} |")
    else:
        free = aa.free_openrouter_models(ranking, openrouter_rows)
        picks[pe.AA_ROUTE] = free[0][1] if free else None
        for score, model in free[:5]:
            lines.append(f"| {pe.AA_ROUTE} candidate | {model} | {score:g} | {present(env, 'OPENROUTER_PRESENT')} |")
    orca = aa.free_orcarouter_models(ranking, orca_rows)
    picks[pe.ORCA_ROUTE] = orca[0][1] if orca else None
    for model in aa.orcarouter_free_ids(orca_rows):
        lines.append(f"| {pe.ORCA_ROUTE} candidate | {model} | {score_text(ranking.score(model))} | "
                     f"{present(env, 'ORCAROUTER_PRESENT')} |")
    zro = ranking.score(pe.ZRO_MODEL)
    picks[pe.ZRO_ROUTE] = pe.ZRO_MODEL if zro is not None else None
    lines.append(f"| {pe.ZRO_ROUTE} | {pe.ZRO_MODEL} | {score_text(zro)} | {present(env, 'ZRO_PRESENT')} |")
    lines += [sandbase, "", "Would use:"]
    for route, model in picks.items():
        lines.append(f"- {route}: {model or 'none (no AA-rated free model)'}")
    lines += ["", aa.ATTRIBUTION]
    return "\n".join(lines) + "\n"


def main():
    env = os.environ
    session = requests.Session()
    try:
        openrouter_rows = catalog.read_catalog()[1]
    except catalog.Unavailable:
        openrouter_rows = None
    text = preview(session, env, openrouter_rows, aa.orcarouter_catalog(session))
    print(text)
    if path := env.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(text)


if __name__ == "__main__":
    main()
