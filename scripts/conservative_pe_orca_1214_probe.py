"""One owner-confirmed, non-publishing probe for the exact OrcaRouter 1214 free alias."""

import argparse
from decimal import Decimal
import json
import os
import re
import sys

import requests

from scripts import build_conservative_pe as pe
from scripts.conservative_pe_free_fill import require_pinned_1214_free

MODEL = pe.ORCA_1214_FREE_MODEL
PROMPT = "For this API capability check, reply with just the digit 4 as the answer to 2 + 2."


def parse(response):
    return response.json(parse_float=Decimal, object_pairs_hook=pe.orca_1214_json_object)


def probe(session, key):
    # Zero pricing and the provider's documented no-paid-fallback guarantee are
    # prerequisites; inspecting the receipt afterwards cannot prevent a charge.
    try:
        require_pinned_1214_free(session)
    except pe.Invalid:
        return {"status": "exact-zero-price-preflight-failed"}

    auth = {"Authorization": "Bearer " + key}
    try:
        response = session.post(
            pe.ORCA_BASE + "/chat/completions",
            headers={**auth, pe.ORCA_INCLUDE_COST_HEADER: "true"},
            json={"model": MODEL, "reasoning_effort": "max", "max_tokens": 256,
                  "messages": [{"role": "user", "content": PROMPT}]},
            timeout=(10, 90), allow_redirects=False,
        )
    except requests.RequestException:
        return {"status": "request-unconfirmed", "requested_effort": "max"}

    result = {"http": response.status_code, "requested_effort": "max"}
    if response.status_code != 200:
        retry = response.headers.get("Retry-After", "")
        if response.status_code == 429 and re.fullmatch(r"[0-9]{1,7}", retry):
            result["retry_after_seconds"] = int(retry)
        return {**result, "status": "rate-limited" if response.status_code == 429 else "request-rejected"}

    try:
        payload = parse(response)
        reason, accepted = pe.orca_1214_receipt(payload, response.headers)
        if not accepted:
            return {**result, "status": "response-not-verified", "reason": reason}
        choices = payload.get("choices")
        if payload.get("error") or not isinstance(choices, list) or not choices:
            return {**result, "status": "completion-missing"}
    except ValueError:
        return {**result, "status": "invalid-response-json"}

    request_id = response.headers["X-Orca-Request-Id"]
    try:
        receipt = session.get(
            pe.ORCA_BASE + "/generation", params={"id": request_id},
            headers=auth, timeout=(10, 15), allow_redirects=False,
        )
        if receipt.status_code != 200:
            return {**result, "status": "settlement-unverified", "receipt_http": receipt.status_code}
        wrapper = parse(receipt)
        data = wrapper.get("data") if isinstance(wrapper, dict) else None
    except (requests.RequestException, ValueError):
        return {**result, "status": "settlement-unverified"}

    if (not isinstance(data, dict) or data.get("id") != request_id
            or data.get("model") not in (MODEL, pe.ORCA_1214_UPSTREAM_MODEL)
            or data.get("cost_currency") != "USD"):
        return {**result, "status": "settlement-unverified"}
    cost = data.get("total_cost")
    if type(cost) not in (int, Decimal) or (type(cost) is Decimal and not cost.is_finite()):
        return {**result, "status": "settlement-unverified"}
    if cost != 0:
        return {**result, "status": "nonzero-settled-cost"}

    # The public OrcaRouter receipt/headers document billing and model, not an
    # attestation of the upstream's effective reasoning effort. Do not mistake
    # a request echo, a token count, or successful execution for that proof.
    return {**result, "status": "settled-zero-effort-unverified",
            "settled_cost_usd": 0, "version": "1214", "effective_effort": None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-free-probe", action="store_true")
    args = parser.parse_args(argv)
    key = os.environ.get(pe.ORCA_SECRET, "").strip()
    if not args.confirm_free_probe or not key:
        result = {"status": "confirmation-or-key-required"}
    else:
        with requests.Session() as session:
            result = probe(session, key)

    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "settled-zero-effort-unverified" else 1


if __name__ == "__main__":
    sys.exit(main())
