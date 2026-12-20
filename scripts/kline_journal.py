"""Standard-library correction journal union, shared by collectors and Git publishers."""
from datetime import datetime, timedelta, timezone
import json

# Main journal only (docs/report/kline-corrections.json on main). The kline-archive
# branch keeps its own permanent journal and never passes through prune_main_journal.
RETENTION_DAYS = 92
# Safety cap below GitHub's 100 MB single-file limit (~520 bytes per line, so
# ~63 MB). If more events arrive than fit, the newest are kept first.
MAX_EVENTS = 120_000
# Linked to permanent archive audits; replayed from the archive if missing.
PERMANENT_REASON_PREFIX = 'kline-archive/'
TRANSIENT_SCALE_HOLD = PERMANENT_REASON_PREFIX + "transient-scale-unrepaired"
TRANSIENT_SCALE_RELEASE = PERMANENT_REASON_PREFIX + "transient-scale-restored"


def merge_logs(current, incoming):
    """Concurrent collector artifacts retain the union of append-only events."""
    if incoming.get('version') != 1 or not isinstance(incoming.get('events'), list):
        raise ValueError('Invalid correction artifact')
    events = {e['id']: e for e in current.get('events', [])}
    events.update({e['id']: e for e in incoming['events']})
    ordered = sorted(events.values(), key=lambda e: (e['loggedAt'], e['id']))
    blocked = {(q['symbol'],q['date']):q for q in current.get('quarantined', [])}
    for event in ordered:
        key = event['symbol'], event['date']
        if event['status'] == 'quarantined':
            blocked[key] = dict(symbol=key[0], date=key[1], reason=event.get('reason'))
        elif event['status'] == 'corrected':
            if event.get('reason') != TRANSIENT_SCALE_RELEASE or blocked.get(key, {}).get('reason') == TRANSIENT_SCALE_HOLD:
                blocked.pop(key, None)
    return dict(version=1, quarantined=[blocked[k] for k in sorted(blocked)], events=ordered)


def fact(event):
    """What an event says, without when/where it was fetched."""
    return event['status'], event.get('reason'), event.get('old'), event.get('new')


def permanent(event):
    return event['status'] == 'quarantined' or str(event.get('reason') or '').startswith(PERMANENT_REASON_PREFIX)


def logged_at(event):
    # Python 3.10 (the scheduled jobs) does not parse a trailing "Z".
    moment = datetime.fromisoformat(event['loggedAt'].replace('Z', '+00:00'))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def prune_main_journal(journal, now=None):
    """Main journal retention; the quarantine list itself is never pruned.

    Drops unfinished-session ("deferred") rows, which never entered storage; an
    event repeating the previous retained event for the same symbol/date (a retry
    seeing the same bad or revised bar); and events older than RETENTION_DAYS, except
    quarantines and archive-linked audits.
    """
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=RETENTION_DAYS)
    last, kept = {}, []
    for event in sorted(journal['events'], key=lambda e: (e['loggedAt'], e['id'])):
        if event['status'] == 'deferred':
            continue
        key = event['symbol'], event['date']
        if key in last and fact(last[key]) == fact(event):
            continue
        # A repeat of an aged-out event becomes the retained first occurrence.
        if permanent(event) or logged_at(event) >= cutoff:
            last[key] = event
            kept.append(event)
    if len(kept) > MAX_EVENTS:
        keep = {id(e) for e in kept if permanent(e)}
        keep.update(id(e) for e in [e for e in kept if not permanent(e)][-(MAX_EVENTS - len(keep)):])
        kept = [e for e in kept if id(e) in keep]
    return dict(version=1, quarantined=journal['quarantined'], events=kept)


def dump_journal(journal):
    """One event per line: compact, still line-diffable and valid JSON."""
    line = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    rows = lambda values: ',\n'.join(line(v) for v in values)
    return ('{"version":1,"quarantined":[\n' + rows(journal['quarantined'])
            + '\n],"events":[\n' + rows(journal['events']) + '\n]}\n')

# Keep the manifest and each download independently below GitHub's warning/limit.
# Immutable content-addresses let a reader holding the preceding manifest finish safely.
HEAD = 'kline-corrections.json'
PROJECTION = 'kline-quarantine.json'
PARTS = 'kline-correction-events'
MAX_HEAD_BYTES = 20_000_000
SHARD_TARGET = 2_000_000
FORMAT_THRESHOLD = 1_000_000


def _json(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _digest(value):
    import hashlib
    return hashlib.sha256(value).hexdigest()


def shard_path(name):
    import re
    return isinstance(name, str) and re.fullmatch(
        r'kline-correction-events/[0-9]{4}-(?:0[1-9]|1[0-2])-[0-9a-f]{64}\.json\.gz', name) is not None


def project(logical):
    return _json({'version': 1, 'quarantined': logical['quarantined']}) + b'\n'


def unpack(body, lookup):
    """Read either retained v1 or verified v2. Missing/mismatched evidence is never empty history."""
    import gzip
    import io
    j = json.loads(body)
    failure = 'Invalid K-line correction log'
    if j.get('version') == 1 and isinstance(j.get('quarantined'), list) and isinstance(j.get('events'), list):
        return j
    if (j.get('version') != 2 or not isinstance(j.get('shards'), list)
            or not isinstance(j.get('quarantineSha256'), str) or type(j.get('count')) is not int):
        raise ValueError(failure)
    projection = lookup(PROJECTION)
    if _digest(projection) != j['quarantineSha256']:
        raise ValueError(failure + ': quarantine projection mismatch')
    small = json.loads(projection)
    if small.get('version') != 1 or not isinstance(small.get('quarantined'), list):
        raise ValueError(failure + ': invalid quarantine projection')
    events, seen = [], set()
    for part in j['shards']:
        if not isinstance(part, dict):
            raise ValueError(failure + ': invalid shard')
        name = part.get('file')
        if not shard_path(name) or name in seen:
            raise ValueError(failure + ': invalid shard name')
        seen.add(name)
        zipped = lookup(name)
        if _digest(zipped) != name[-72:-8]:
            raise ValueError(failure + ': shard digest mismatch')
        with gzip.GzipFile(fileobj=io.BytesIO(zipped)) as gz:
            plain = gz.read(SHARD_TARGET + 1)
        if len(plain) > SHARD_TARGET:
            raise ValueError(failure + ': oversized shard')
        rows = json.loads(plain)
        if (not isinstance(rows, list) or not rows or len(rows) != part.get('count')
                or any(row['loggedAt'][:7] != name.split('/')[1][:7] for row in rows)):
            raise ValueError(failure + ': invalid shard contents')
        events.extend(rows)
    if len(events) != j['count']:
        raise ValueError(failure + ': incomplete history')
    return {'version': 1, 'quarantined': small['quarantined'], 'events': events}


def pack(journal, *, force=False):
    """Return one atomically publishable family. Migrating v1 does not discard ANY original event."""
    import gzip
    import re
    logical = dump_journal(journal).encode()
    files = {PROJECTION: project(journal)}
    if not force and len(logical) < FORMAT_THRESHOLD:
        return {**files, HEAD: logical}
    manifest = {'version': 2, 'count': len(journal['events']), 'quarantineSha256': _digest(files[PROJECTION]), 'shards': []}
    month, rows, size = None, [], 2
    def flush():
        if not rows:
            return
        payload = gzip.compress(b'[' + b','.join(rows) + b']', mtime=0)
        name = f'{PARTS}/{month}-{_digest(payload)}.json.gz'
        files[name] = payload
        manifest['shards'].append({'file': name, 'count': len(rows)})
    for event in sorted(journal['events'], key=lambda e: (e['loggedAt'], e['id'])):
        stamp, encoded = event['loggedAt'][:7], _json(event)
        if not re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', stamp) or len(encoded) + 2 > SHARD_TARGET:
            raise ValueError('Invalid K-line correction log: invalid month or oversized event')
        if stamp != month or size + len(encoded) + 1 > SHARD_TARGET:
            flush()
            month, rows, size = stamp, [], 2
        rows.append(encoded)
        size += len(encoded) + 1
    flush()
    files[HEAD] = _json(manifest) + b'\n'
    if len(files[HEAD]) >= MAX_HEAD_BYTES or len(files[PROJECTION]) >= MAX_HEAD_BYTES:
        raise ValueError('Refusing oversized correction manifest or quarantine projection')
    return files


def read_path(path):
    from pathlib import Path
    file = Path(path)
    return unpack(file.read_bytes(), lambda name: (file.parent / name).read_bytes())


def write_path(path, logical, *, force=False):
    import os
    from pathlib import Path
    import tempfile
    target = Path(path)
    files = pack(logical, force=force)
    for name in [*(n for n in files if n != HEAD), HEAD]:
        data = files[name]
        dest = target if name == HEAD else target.parent / name
        if dest.is_file() and dest.read_bytes() == data:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
            out.write(data)
        os.replace(out.name, dest)
    # Only obsolete, correctly named immutable family members may be pruned. The
    # publisher builds its own atomic tree and retries races from the latest tip.
    for candidate in (target.parent / PARTS).glob('*.json.gz'):
        relative = f'{PARTS}/{candidate.name}'
        if shard_path(relative) and relative not in files:
            candidate.unlink()


def _main():
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description='Migrate a journal or export a self-contained collector/test copy.')
    parser.add_argument('operation', choices=('migrate', 'export'))
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path, nargs='?')
    args = parser.parse_args()
    doc = read_path(args.source)
    if args.operation == 'migrate':
        write_path(args.source, doc, force=True)
    elif args.destination is not None:
        args.destination.write_text(dump_journal(doc), encoding='utf-8')
    else:
        parser.error('export needs destination')


if __name__ == '__main__':
    _main()
