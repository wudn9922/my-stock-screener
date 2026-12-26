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


def score_text(ranking, model, effort):
    return aa.score_label(model, *aa.model_score(ranking, model, effort))


def preview(session, env, openrouter_rows, orca_rows):
    ranking = aa.fetch(session, env.get("ARTIFICIAL_ANALYSIS_API_KEY"))
    lines = ["## AA model preview (no model requests)", ""]
    if ranking:
        lines.append(f"AA ranking: {len(ranking.entries)} models, index {ranking.version or '-'}")
    else:
        lines.append(f"AA ranking: {ranking.status}. Without it only the 30-day refresh runs and no free route is added.")
    lines += ["", "| Route | Model | 分數（AA／自測） | Key | 送出思考等級 |", "|---|---|---:|---|---|"]

    def add(route, model, effort, key):
        value = score_text(ranking, model, effort) if ranking else "未評分"
        lines.append(f"| {route} | {model} | {value} | {key} | {effort or '未送'} |")

    rows = {row["id"]: row for row in pe.load_providers()}
    for key, row in rows.items():
        add(key, row["model"], aa.provider_effort(row), "-")
    if not ranking:
        lines.append(f"| {pe.SANDBASE_ROUTE} | free catalog checked at runtime | - | "
                     f"{present(env, 'SANDBASE_PRESENT')} | max |")
        return "\n".join(lines) + "\n"

    picks = {}
    if openrouter_rows is None:
        lines.append(f"| {pe.AA_ROUTE} | catalog unavailable | 未評分 | {present(env, 'OPENROUTER_PRESENT')} | - |")
    else:
        free = aa.free_openrouter_models(ranking, openrouter_rows)
        picks[pe.AA_ROUTE] = free[0][1] if free else None
        by_model = aa.openrouter_rows_by_id(openrouter_rows)
        for _, model in free[:5]:
            add(f"{pe.AA_ROUTE} candidate", model, aa.openrouter_effort(by_model[model]), present(env, 'OPENROUTER_PRESENT'))
    orca = aa.free_orcarouter_models(ranking, orca_rows)
    picks[pe.ORCA_ROUTE] = orca[0][1] if orca else None
    for model in aa.orcarouter_free_ids(orca_rows):
        add(f"{pe.ORCA_ROUTE} candidate", model, aa.orcarouter_effort(model), present(env, 'ORCAROUTER_PRESENT'))
    zro = pe.aa_zro_provider()
    add(pe.ZRO_ROUTE, zro["model"], aa.provider_effort(zro), present(env, 'ZRO_PRESENT'))
    picks[pe.ZRO_ROUTE] = zro["model"]

    # The preview deliberately receives no SandBase or Gemini inference key.
    # Show the real preference order/effort without pretending the account's
    # authenticated free catalog, or its remaining daily quota, was checked.
    for model in pe.SANDBASE_MODELS:
        row = pe.aa_sandbase_provider(model)
        add(f"{pe.SANDBASE_ROUTE} candidate", model, aa.provider_effort(row), present(env, 'SANDBASE_PRESENT'))
    picks[pe.SANDBASE_ROUTE] = f"{pe.SANDBASE_MODELS[0]} first, otherwise {pe.SANDBASE_MODELS[1]} (if present in free catalog)"
    lines.append(f"| {pe.GEMINI_AA_ROUTE} | new model (if a better free model is available) | runtime AA lookup | - | high |")
    lines += ["", "Would use (if key and free quota available; account free catalog checked at runtime):"]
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
