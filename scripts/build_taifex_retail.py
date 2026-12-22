"""Build Atlas' TAIFEX residual positioning series (public aggregate; never trade/notify).

On first run require complete history since TMF's listing. Later runs append whole
pairs of reports only. Unpublished or invalid data must never touch the old file.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right, insort
import calendar
from datetime import date, datetime, timedelta
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

if __package__:
    from .taifex_retail_source import SourceError, fetch_range
else:
    from taifex_retail_source import SourceError, fetch_range

INCEPTION = date(2024, 7, 29)
ANCHOR = date(2026, 12, 11)
SYMBOLS = ('TMF', 'MTX')
COUNTS = ('totalOi', 'institutionalLong', 'institutionalShort')
EXPECTED = {'TMF': 50.51, 'MTX': -9.94}
# Independent audit: keep the weekly MTX expiry's 12 lots even when their
# omission happens to leave the displayed 2-decimal percentage unchanged.
ANCHOR_COUNTS = {'TMF': (94606, 9784, 57571), 'MTX': (34289, 11232, 7825)}
OUTPUT = Path('docs/report/taifex-retail-positioning.json')
SCHEMA_VERSION = 1
MAX_SAFE_INT = 2**53 - 1
# XTAI 4.13.2 omits these ad-hoc closures. Require an exchange notice,
# never infer closure from absent market/institution rows or a quiet product.
TAIFEX_CLOSURES = {
    date(2024, 10, 31): 'https://www.taifex.com.tw/cht/11/newsDetail?idx=15446&newsType=1',
    date(2026, 7, 10): 'https://www.taifex.com.tw/enl/eng11/newsDetail?idx=10470&newsType=1',
    date(2026, 10, 23): 'https://www.taifex.com.tw/cht/11/newsDetail?idx=17441&newsType=1',
}


class IntegrityError(ValueError):
    """An invalid or non-comparable value cannot be used for publication."""


def tw_sessions(end):
    cal = xcals.get_calendar('XTAI', start=INCEPTION-timedelta(days=7), end=end+timedelta(days=7))
    return [stamp.date() for stamp in cal.sessions_in_range(INCEPTION.isoformat(), end.isoformat())
            if stamp.date() not in TAIFEX_CLOSURES]


def year_before(day):
    return day.replace(year=day.year-1, day=min(day.day, calendar.monthrange(day.year-1, day.month)[1]))


def ratio_of(row, context):
    if not isinstance(row, dict) or row.keys() != set(COUNTS):
        raise IntegrityError(f'{context}: unexpectedly shaped OI counts')
    total, long, short = (row[key] for key in COUNTS)
    if (any(type(x) is not int for x in (total, long, short)) or
            not (0 < total <= MAX_SAFE_INT and 0 <= long <= total and 0 <= short <= total)):
        raise IntegrityError(f'{context}: invalid one-sided OI / institutional positions')
    return Fraction(100*((total-long)-(total-short)), total)


def rounded(value):
    return round(float(value), 6)


def build(records, sessions):
    if not sessions or sessions[0] != INCEPTION or sessions != sorted(set(sessions)) or set(sessions) != set(records):
        raise IntegrityError('TAIFEX session coverage changed; refusing to create gaps or fill zeroes')
    points = []
    ratios = {sym: [] for sym in SYMBOLS}
    ranks = {sym: [] for sym in SYMBOLS}
    left = 0
    for idx, day in enumerate(sessions):
        both = records[day]
        if not isinstance(both, dict) or set(both) != set(SYMBOLS):
            raise IntegrityError(f'{day}: both TMF and MTX are required')
        cutoff = year_before(day)  # one full calendar year, (anniversary, as-of], not 252 calendar days
        while sessions[left] <= cutoff:
            for sym in SYMBOLS:
                ranks[sym].pop(bisect_left(ranks[sym], ratios[sym][left]))
            left += 1
        point = {'date': day.isoformat()}
        for sym in SYMBOLS:
            row = both[sym]
            current = ratio_of(row, f'{day}/{sym}')
            if day == ANCHOR and (round(current, 2) != Fraction(str(EXPECTED[sym])) or
                                  tuple(row[key] for key in COUNTS) != ANCHOR_COUNTS[sym]):
                raise IntegrityError(f'{day}/{sym}: reference audit failed, preserving previous output')
            insort(ranks[sym], current)
            ratios[sym].append(current)
            n = len(ranks[sym])
            below, end_ties = bisect_left(ranks[sym], current), bisect_right(ranks[sym], current)
            point[sym] = {
                **{key: row[key] for key in COUNTS},
                'retailLong': row['totalOi']-row['institutionalLong'],
                'retailShort': row['totalOi']-row['institutionalShort'],
                'ratioPct': rounded(current),
                'weekChangePp': rounded(current-ratios[sym][idx-5]) if idx >= 5 else None,
                'percentile1y': rounded(Fraction(100*(below+end_ties), 2*n)) if cutoff >= INCEPTION else None,
            }
        points.append(point)
    return {'schemaVersion': SCHEMA_VERSION, 'inception': INCEPTION.isoformat(), 'asOf': sessions[-1].isoformat(), 'history': points}


def read_prior(output, sessions):
    with output.open(encoding='utf-8') as stream:
        prior = json.load(stream)
    if (not isinstance(prior, dict) or type(prior.get('schemaVersion')) is not int or
            prior['schemaVersion'] != SCHEMA_VERSION or prior.get('inception') != INCEPTION.isoformat() or
            not isinstance(prior.get('history'), list) or not prior['history']):
        raise IntegrityError('previous file is not a valid full aggregate; refusing to replace it')
    history = prior['history']
    days = [date.fromisoformat(p['date']) for p in history]
    if not sessions or days != sessions[:len(days)] or days[-1].isoformat() != prior.get('asOf'):
        raise IntegrityError('previous trading dates missing/duplicated/out of order; retaining file')
    raw = {d: {sym: {key: p[sym][key] for key in COUNTS} for sym in SYMBOLS} for d, p in zip(days, history, strict=True)}
    if build(raw, days) != prior:
        raise IntegrityError('previous aggregate/derived values do not reconcile; retaining file')
    return raw


def refresh(output, target, *, fetch=None, calendar_sessions=tw_sessions):
    if target < INCEPTION:
        return 'closed'
    # A late/replayed schedule targeting an earlier date cannot roll history back.
    expected = calendar_sessions(target)
    if not expected or expected[-1] != target:
        return 'closed'
    prev = read_prior(output, expected) if output.exists() else {}
    if target in prev:
        return 'current'
    needed = expected[len(prev):]
    # Last actual session before the TMF launch (TAIFEX history, incl. July typhoon).
    previous_session = expected[len(prev)-1] if prev else date(2024, 7, 26)
    new = fetch_range(needed[0], target, previous_session=previous_session) if fetch is None else fetch(needed[0], target)
    if not isinstance(new, dict) or set(new) - set(needed):
        raise IntegrityError('unexpected source dates')
    if target not in new:
        # Neither source has a publishable pair for the requested final trading day.
        return 'not_published'
    missing = sorted(set(needed)-set(new))
    if missing:
        raise IntegrityError(f'{len(missing)} expected trading date(s) missing, first {missing[0]}; nothing published')
    payload = build({**prev, **new}, expected)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=output.parent, prefix='.' + output.name + '.')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, output)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return 'updated'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--as-of', type=date.fromisoformat)
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args(argv)
    now = datetime.now(ZoneInfo('Asia/Taipei'))
    target = args.as_of or now.date()
    status = 'invalid'
    try:
        if target > now.date():
            raise IntegrityError('cannot publish a future trading date')
        if target == now.date() and now.hour < 15:
            status = 'not_published'
        else:
            status = refresh(args.output, target)
    except (SourceError, IntegrityError, KeyError, TypeError, ValueError, OSError) as exc:
        print(f'TAIFEX {target}: retained prior publication: {exc}', file=sys.stderr)
    if args.github_output:
        with args.github_output.open('a', encoding='utf-8') as stream:
            print(f'ready={str(status == "updated").lower()}', file=stream)
    print(f'TAIFEX {target}: {status}')
    return int(status == 'invalid')


if __name__ == '__main__':
    raise SystemExit(main())
