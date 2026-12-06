"""Finite-lived evidence for explicit zeros in completed official TW reports."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re

if __package__:
    from .official_tw_quotes import MIN_COMPLETE_QUOTE_ROWS, url_candidates
else:
    from official_tw_quotes import MIN_COMPLETE_QUOTE_ROWS, url_candidates

NAME = 'tw-gap-no-bars.json'
VERSION = 1
PROOF = 'official-explicit-zero-volume'
TTL = timedelta(days=30)
MAX_BYTES = 16 * 1024 * 1024
STOCK = re.compile(r'[0-9A-Z]+\.TW(?:O)?')


def exchange_of(symbol):
    return 'tpex' if symbol.endswith('.TWO') else 'twse'


def valid_identity(symbol, session, entry):
    try:
        return (type(entry) is dict and set(entry) == {'firstDate', 'kind'}
                and date.fromisoformat(entry['firstDate']).isoformat() == entry['firstDate'] <= session
                and entry['kind'] in ('stock', 'etf', 'fund', 'bond', 'warrant', 'other')
                and STOCK.fullmatch(symbol) is not None)
    except (TypeError, ValueError):
        return False


def evidence_cutoff(day):
    # Do not certify the preliminary regular-session report before the
    # after-hours fixed-price session and subsequent daily publication.
    return datetime.fromisoformat(day + 'T00:00:00+08:00') + timedelta(days=1)


def parse_entry(key, row):
    market, symbol, day = key.split('/')
    checked = datetime.fromisoformat(row['checkedAt'])
    expiry = datetime.fromisoformat(row['expiresAt'])
    exchange = exchange_of(symbol)
    if (market != 'tw' or date.fromisoformat(day).isoformat() != day
            or checked.utcoffset() != timedelta(0) or expiry - checked != TTL or checked < evidence_cutoff(day)
            or set(row) != {'reason', 'url', 'sha256', 'checkedAt', 'expiresAt', 'identity', 'quoteRows'}
            or row['reason'] != PROOF or row['url'] not in url_candidates(exchange, day)
            or re.fullmatch('[a-f0-9]{64}', row['sha256']) is None
            or type(row['quoteRows']) is not int or row['quoteRows'] < MIN_COMPLETE_QUOTE_ROWS
            or not valid_identity(symbol, day, row['identity'])):
        raise ValueError('Invalid official TW zero-volume receipt')
    return symbol, day, checked, expiry


def read(root, *, strict=False):
    """Invalid/unknown metadata never hides a gap; the publisher validates new metadata strictly."""
    path = Path(root) / NAME
    try:
        if path.is_symlink():
            raise ValueError('Unsafe TW zero-volume receipt path')
        if path.stat().st_size > MAX_BYTES:
            raise ValueError('TW zero-volume receipts too large')
        def unique(pairs):
            value = dict(pairs)
            if len(value) != len(pairs):
                raise ValueError('Duplicate key in TW zero-volume receipts')
            return value

        doc = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
        if (type(doc) is not dict or set(doc) != {'version', 'receipts'}
                or type(doc['version']) is not int or doc['version'] != VERSION or type(doc['receipts']) is not dict):
            raise ValueError('Unknown TW zero-volume receipt format')
        for key, row in doc['receipts'].items():
            parse_entry(key, row)
        return doc['receipts'], 'ok'
    except FileNotFoundError:
        return {}, 'absent'
    except (AttributeError, OSError, TypeError, KeyError, ValueError) as exc:
        if strict:
            raise ValueError('Invalid TW zero-volume receipt metadata') from exc
        return {}, 'invalid'


def build_row(source, identity, now):
    now = now.astimezone(timezone.utc)
    return dict(reason=PROOF, url=source['url'], sha256=source['sha256'],
                checkedAt=now.isoformat(), expiresAt=(now + TTL).isoformat(),
                identity=identity, quoteRows=source['rows'])
