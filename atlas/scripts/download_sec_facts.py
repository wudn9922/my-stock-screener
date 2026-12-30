"""Put SEC's nightly companyfacts.zip (every company, about 1.4 GB) on disk for the SEC steps of financials.yml.

  python scripts/download_sec_facts.py <file>
  Env: SEC_USER_AGENT (contact e-mail, as for every SEC request), GITHUB_ENV (receives SEC_FACTS_ARCHIVE).

One download replaces a request per company, so a whole reporting season fits in one run. The file is only used when
it is complete, a real archive and recent. Otherwise this prints a warning and exits 0: the later steps then ask SEC
company by company with their own small limits, as before.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import os
from pathlib import Path
import sys
import time
import urllib.request

import sec_client

MIN_COMPANIES = 15_000          # 21,091 on 2026-12-23
MAX_AGE = timedelta(days=5)     # SEC rebuilds it on business nights; a long weekend is normal
BUDGET_SECONDS = 420
CHUNK = 1 << 20


class Unusable(RuntimeError):
    """The download is not a complete, recent archive."""


def download(url, user_agent, target, now, opener=urllib.request.urlopen, clock=time.monotonic):
    """→ companies in the archive now at `target`. Unusable / OSError leave no file behind."""
    stop = clock() + BUDGET_SECONDS
    part = target.with_name(target.name + ".part")
    try:
        with opener(sec_client.sec_request(url, user_agent, accept="application/zip"), timeout=60) as response, part.open("wb") as out:
            size = int(response.headers.get("Content-Length") or 0)
            built = parsedate_to_datetime(response.headers.get("Last-Modified") or "")
            if now - built > MAX_AGE:
                raise Unusable(f"last rebuilt {built:%Y-%m-%d}")
            while block := response.read(CHUNK):
                out.write(block)
                if clock() > stop:
                    raise Unusable("too slow")
        if not size or part.stat().st_size != size:
            raise Unusable(f"{part.stat().st_size} of {size} bytes")
        companies = len(sec_client.FactsArchive(part).names)
        if companies < MIN_COMPANIES:
            raise Unusable(f"only {companies} companies")
        part.replace(target)
        return companies
    finally:
        part.unlink(missing_ok=True)


def main(argv, environ):
    target = Path(argv[0])
    agent = (environ.get(sec_client.USER_AGENT_ENV) or "").strip()
    if not agent:
        print("SEC companyfacts archive: no contact set, not downloaded")
        return
    started = time.monotonic()
    try:
        companies = download(sec_client.BULK_FACTS_URL, sec_client.resolve_user_agent({sec_client.USER_AGENT_ENV: agent}),
                             target, datetime.now(timezone.utc))
    except Exception as error:  # noqa: BLE001 - the later steps have their own way to SEC
        print(f"::warning::SEC companyfacts archive not used ({type(error).__name__}: {error}); asking company by company")
        return
    if environ.get("GITHUB_ENV"):
        with open(environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
            env.write(f"{sec_client.FACTS_ARCHIVE_ENV}={target}\n")
    print(f"SEC companyfacts archive: {companies} companies, {target.stat().st_size / 1e9:.2f} GB, "
          f"{time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:], os.environ)
