"""Public price diagnostics only. No account, BYOK/private routing or quality proof.

python -m scripts.conservative_pe_catalog                   # offline example
python -m scripts.conservative_pe_catalog --public-metadata # anonymous GET only

The endpoint API does not normally return structured canonical revisions.
Never parse a display name as one or borrow pricing from top_provider.
https://openrouter.ai/docs/guides/overview/models#pricing-object
https://openrouter.ai/docs/api/api-reference/endpoints/list-endpoints
"""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from http.client import HTTPException, HTTPSConnection
import json
import re
import time

from scripts import conservative_pe_qualification as policy

HOST = "openrouter.ai"
BASE = "/api/v1/models"
PAGE, PAGES, SAMPLES = 500, 2, 3
LIMIT = 4 * 1024 * 1024
SLUG = re.compile(r"(?!openrouter/)[a-z0-9][a-z0-9-]{0,63}/[a-z0-9][a-z0-9._-]{0,127}")
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}(?:/[a-z0-9][a-z0-9._-]{0,63}){0,3}")


class Unavailable(Exception):
    """Fixed error labels only; don't echo an untrusted origin response."""


def valid_id(value):
    return (isinstance(value, str) and value.endswith(":free")
            and SLUG.fullmatch(value[:-5]) is not None and ".." not in value
            and not re.search(r"(?:/|[-._])(?:auto|default|latest):free$", value))


def free_id(value):
    # Standalone diagnostics keep the existing exclusion. Only an independently
    # reviewed production binding may opt a temporary offer into the pool.
    return valid_id(value) and "muse-ember" not in value


def unique(pairs):
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate field")
    return row


def invalid(_):
    raise ValueError("nonfinite number")


def get_data(path):
    # Standard HTTPSConnection has neither netrc/proxy discovery, cookies nor
    # redirects. No link from a catalog response is ever followed.
    pages = {f"{BASE}?offset={i * PAGE}&limit={PAGE}" for i in range(PAGES)}
    suffix = path.removeprefix(BASE + "/").removesuffix("/endpoints")
    if path not in pages and not (valid_id(suffix) and path == f"{BASE}/{suffix}/endpoints"):
        raise Unavailable("invalid-path")
    conn = HTTPSConnection(HOST, timeout=8)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Accept-Encoding": "identity"})
        response = conn.getresponse()
        if response.status != 200:
            raise Unavailable("rate-limited" if response.status == 429 else "http-unavailable")
        if (response.getheader("Content-Type", "").split(";")[0].lower() != "application/json"
                or response.getheader("Content-Encoding", "identity").lower() != "identity"):
            raise Unavailable("invalid-format")
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise Unavailable("response-too-large")
        payload = json.loads(raw.decode("utf-8"), parse_float=Decimal,
                             parse_constant=invalid, object_pairs_hook=unique)
        return payload["data"]
    except (HTTPException, OSError, ValueError, RecursionError, InvalidOperation, TypeError, KeyError):
        raise Unavailable("metadata-unavailable") from None
    finally:
        conn.close()


def prices(sheet):
    """Missing, malformed, changed and extra fees are NOT a zero price."""
    if not isinstance(sheet, dict):
        return ["missing-pricing"]
    issues = ["missing:" + k for k in sorted(policy.CHARGES - sheet.keys())]
    if "overrides" in sheet:
        issues.append("conditional-pricing")
    # A neutral discount and explicit zero for unused image/search units are
    # not substitutes for any required price; unknown extras always block.
    known = policy.CHARGES | {"discount", "image", "web_search"}
    if sheet.keys() - known - {"overrides"}:
        issues.append("unknown-price-field")
    for key in sorted(sheet.keys() & known):
        if not policy.zero(sheet[key]):
            issues.append("nonzero-or-invalid:" + key)
    return issues


def deprecation(row):
    """Deprecation isn't the end of a promotion. Use UTC start for a date."""
    raw = row.get("expiration_date", "")
    if raw is None:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
            return int(datetime.fromisoformat(raw).replace(tzinfo=UTC).timestamp())
        if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-](?:0\d|1[0-3]):[0-5]\d|[+-]14:00)", raw):
            return int(datetime.fromisoformat(raw).timestamp())
    except (ValueError, OverflowError, TypeError):
        pass
    return 0


def token_limit(value):
    return value if type(value) is int and 0 < value <= 1_000_000_000 else None


@dataclass(frozen=True)
class Binding:
    """Independent trusted fixture only. NOT deserialized from a public response."""
    model: str
    revision: str
    endpoint: str
    context: int
    max_output: int
    max_prompt: int
    observed: int
    expires: int
    proofs: frozenset[str]


def bound(binding, identity, now):
    return (isinstance(binding, Binding)
            and identity == (binding.model, binding.revision, binding.endpoint, binding.context,
                             binding.max_output, binding.max_prompt)
            and policy.current(now, binding.observed, policy.CATALOG_TTL)
            and type(binding.expires) is int and binding.expires > now
            and binding.proofs == policy.PROOFS)


def efforts(row):
    info = row.get("reasoning")
    levels = info.get("supported_efforts") if isinstance(info, dict) else None
    if not isinstance(levels, list) or not all(v in policy.EFFORTS for v in levels):
        return []
    return [v for v in policy.EFFORTS if v in levels]


def diagnose(model, detail, observed, now, *, binding=None):
    """Never produce a Listing or Terms instance from public metadata alone."""
    key = model["id"]
    errors = prices(model.get("pricing"))
    model_sheet_zero = not errors
    ttl = observed + policy.CATALOG_TTL
    cutoff = deprecation(model)
    if cutoff is not None:
        ttl = min(ttl, cutoff)
    if not policy.current(now, observed, policy.CATALOG_TTL) or now >= ttl:
        errors.append("expired-or-unknown-date")
    revision = model.get("canonical_slug")
    if not isinstance(revision, str) or not SLUG.fullmatch(revision) or ".." in revision:
        errors.append("unknown-revision")
        revision = None
    result = {"model": key, "revision": revision, "modelIssues": errors, "endpoints": [],
              "feesExplicitZero": model_sheet_zero, "modelEfforts": efforts(model),
              "observedAt": observed, "deprecationAt": cutoff or None,
              "metadataValidUntil": ttl if now < ttl and now >= observed else None,
              "pricing": "pricing-unproven"}
    if not isinstance(detail, dict) or detail.get("id") != key:
        errors.append("wrong-model")
        return result
    if (not (valid_id(key) if binding else free_id(key)) or type(model.get("created")) is not int or not 0 < model["created"] <= observed
            or type(detail.get("created")) is not int or detail["created"] != model["created"]
            or detail.get("canonical_slug", revision) != revision):
        errors.append("model-version-unproven")
    routes = detail.get("endpoints")
    if not isinstance(routes, list) or not 1 <= len(routes) <= 64:
        errors.append("missing-or-oversize-endpoints")
        return result
    tags = Counter(r.get("tag") for r in routes if isinstance(r, dict) and isinstance(r.get("tag"), str))
    for row in routes:
        row = row if isinstance(row, dict) else {}
        tag = row.get("tag")
        issues = prices(row.get("pricing"))
        endpoint_sheet_zero = not issues
        if not isinstance(tag, str) or not TAG.fullmatch(tag) or ".." in tag:
            tag = None
        # https://openrouter.ai/docs/guides/routing/provider-selection#base-slug-matching
        # Even provider/variant may select several regions. A slash isn't proof.
        if not tag or "/" not in tag or tags[tag] != 1 or any(t.startswith(tag + "/") for t in tags):
            issues.append("exact-endpoint-unproven")
        if row.get("model_id") != key or not revision or row.get("canonical_slug") != revision:
            issues.append("endpoint-revision-unproven")
        if row.get("service_tier", "") is not None:
            issues.append("service-tier-unproven")
        expires = deprecation(row) if "expiration_date" in row else None
        if expires is not None and expires <= now:
            issues.append("endpoint-expired-or-invalid")
        params = row.get("supported_parameters")
        params = params if isinstance(params, list) else []
        output = token_limit(row.get("max_completion_tokens"))
        context = token_limit(row.get("context_length"))
        prompt = token_limit(row.get("max_prompt_tokens"))
        if not (output and context and prompt and max(output, prompt) <= context):
            issues.append("dimensions-unproven")
        identity = (key, revision, tag, context, output, prompt)
        if not bound(binding, identity, now):
            issues.append("leaf-private-byok-unproven")
        complete = not (errors or issues)
        if complete:
            result["pricing"] = "qualified-price"
        result["endpoints"].append({
            "tag": tag, "issues": issues, "pricing": "qualified-price" if complete else "pricing-unproven",
            "feesExplicitZero": endpoint_sheet_zero, "endpointEfforts": efforts(row), "deprecationAt": expires or None,
            "context": context, "maxOutput": output, "maxPrompt": prompt,
            "withinOutputCap": [cap for cap in policy.CAPS if output and cap <= output],
            "responseFormat": "response_format" in params, "maxTokens": "max_tokens" in params,
            "reasoningParameter": "reasoning" in params or "reasoning_effort" in params,
        })
    return result


def choose(rows, selected):
    models = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise Unavailable("invalid-catalog")
        key = row["id"]
        if free_id(key) and "muse-ember" not in str(row.get("canonical_slug", "")).lower():
            if key in models:
                raise Unavailable("ambiguous-catalog")
            models[key] = row
    if selected:
        if any(key not in models for key in selected):
            raise Unavailable("not-in-catalog")
        return [models[key] for key in selected]
    # Sample the least ambiguous prices first, not a ranking or an exhaustive sweep.
    return sorted(models.values(), key=lambda m: (len(prices(m.get("pricing"))), m["id"]))[:SAMPLES]


def discover(selected=()):
    if (len(selected) > SAMPLES or any(not free_id(key) for key in selected)
            or len(set(selected)) != len(selected)):
        raise Unavailable("invalid-selection")
    observed, rows = read_catalog()
    samples = [(row, get_data(f"{BASE}/{row['id']}/endpoints")) for row in choose(rows, selected)]
    now = int(time.time())
    return [diagnose(model, detail, observed, now) for model, detail in samples]


def read_catalog():
    observed = int(time.time())
    rows = []
    # Numeric pagination only, never accept an external URL or even an opaque next link.
    for offset in range(0, PAGE * PAGES, PAGE):
        page = get_data(f"{BASE}?offset={offset}&limit={PAGE}")
        if not isinstance(page, list) or len(page) > PAGE:
            raise Unavailable("invalid-page")
        rows.extend(page)
        if len(page) < PAGE:
            break
    else:
        raise Unavailable("incomplete-catalog")
    return observed, rows


def example():
    # Anonymized shape: the display name isn't an immutable endpoint ID.
    key = "fixture/alpha:free"
    sheet = {"prompt": "0", "completion": "0", "discount": 0}
    model = dict(id=key, pricing=sheet, canonical_slug="fixture/alpha-20261201",
                 created=1798000000, expiration_date=None)
    endpoint = dict(model_id=key, tag="sample", pricing=sheet, service_tier=None,
                    supported_parameters=["reasoning", "max_tokens", "response_format"],
                    context_length=262144, max_completion_tokens=32768)
    return [diagnose(model, dict(id=key, created=model["created"], endpoints=[endpoint]), 1800000000, 1800000000)]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline example by default. No inference, registration or account lookup.",
                                     allow_abbrev=False)
    parser.add_argument("--public-metadata", action="store_true", help="anonymous official metadata only, at most 5 GETs")
    parser.add_argument("--model", action="append", default=[], help="exact listed :free ID, up to three")
    args = parser.parse_args(argv)
    if args.model and not args.public_metadata:
        parser.error("model filtering requires --public-metadata")
    out = {"mode": "public-metadata" if args.public_metadata else "offline-example",
           "eligibility": "not-assessed", "accountAndPromotion": "unknown", "inferenceRequests": 0}
    try:
        samples = discover(args.model) if args.public_metadata else example()
    except Unavailable as exc:
        print(json.dumps(dict(out, error=str(exc))))
        return 1
    issues = Counter(issue for m in samples for item in m["endpoints"] for issue in item["issues"])
    print(json.dumps(dict(out, samples=samples, sampled=len(samples), endpointIssues=dict(issues),
                          qualifiedPrice=sum(r["pricing"] == "qualified-price" for r in samples)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
