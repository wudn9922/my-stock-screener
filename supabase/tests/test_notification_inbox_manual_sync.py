"""The manual inbox SQL is superseded; it must not downgrade the migration."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANUAL = (ROOT / "manual/atlas_notification_inbox.sql").read_text()
MIGRATION = (
    ROOT / "migrations/20261217112907_inbox_read_claim_retention.sql"
).read_text()


def _function(sql: str) -> str:
    start = sql.index("create or replace function public.atlas_notification_inbox")
    end = sql.index("revoke all on function", start)
    return sql[start:end]


def test_manual_file_warns_it_is_superseded():
    head = MANUAL[:600]
    assert "SUPERSEDED" in head
    assert "20261217112907_inbox_read_claim_retention.sql" in head
    assert "do not run" in head.lower()


def test_manual_function_matches_migration():
    assert _function(MANUAL) == _function(MIGRATION)
    assert "readAll" in MANUAL
    assert "interval '30 seconds'" in MANUAL
    assert "interval '3 seconds'" not in MANUAL
