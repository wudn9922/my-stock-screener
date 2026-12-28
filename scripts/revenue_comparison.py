"""A same-filing denominator is valid only for the exact two stored observations."""
import math


def denominator(current, base):
    proof = current.get("revenueComparison")
    if (isinstance(proof, dict) and proof.get("end") == current.get("secEnd")
            and proof.get("baseEnd") == base.get("secEnd") and current["rev"] == proof.get("value")
            and base["rev"] == proof.get("stored") and type(proof.get("comparable")) in (int, float)
            and math.isfinite(proof["comparable"]) and proof["comparable"] > 0):
        return proof["comparable"]
    return base["rev"] if current.get("revenueScope") == base.get("revenueScope") else None


def observation(section, i):
    def at(name):
        col = section.get(name)
        return col[i] if isinstance(col, list) and len(col) == len(section["end"]) else None

    return {"rev": section["values"]["revenue"][i], "secEnd": at("secEnd") or at("end"),
            "revenueComparison": at("revenueComparison"), "revenueScope": (at("yearBasis") or {}).get("revenueScope")}
