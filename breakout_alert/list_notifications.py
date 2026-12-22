"""Per-list notification settings (Atlas 我的 › 清單 › 通知).

Stored as one JSON row per LINE account in `atlas_alert_settings`:

    {"version": 1, "mode": "all" | "custom",
     "lists": {"group:tw_g1": {"ma": true, "drawing": false},
               "watchlist:<uuid>": {"ma": false, "drawing": true}}}

`mode: "all"` (also the default when no row exists, the table is not deployed
or the row is malformed) keeps today's behaviour: MA alerts for every grouped
stock and every monitored watchlist, drawing alerts for every drawing.
In `custom` mode a symbol notifies for an alert type when ANY list containing
it enables that type. Index (大盤) alerts are not list-based and always run.
Settings filter what is alerted only; alert baselines are never pruned because
of them. A baseline that stopped updating while its list was off is rebuilt
silently by the breakout engine, so an old crossing is not sent as today's.
A failed read (not a missing table) enables no list for that round.
"""

import re
from dataclasses import dataclass, field

from breakout_alert.supabase_store import fixed_parameter_map, parameter_ticker_key, rule_watchlist_snapshot

ALL = "all"
CUSTOM = "custom"
KINDS = ("ma", "drawing")
MAX_LISTS = 200
LIST_KEY = re.compile(
    r"^(group:(tw_g[12]|us_g[1-4]|custom_\d{1,18})"
    r"|watchlist:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$"
)
NON_MEMBER_GROUPS = {"", "ungrouped", "admin_index"}


@dataclass(frozen=True)
class ListNotificationSettings:
    mode: str = ALL
    lists: dict = field(default_factory=dict)
    # The stored choices could not be read this round; nothing is known about them.
    unavailable: bool = False

    @property
    def all_lists(self):
        return self.mode != CUSTOM

    def enabled(self, list_key, kind):
        if self.all_lists:
            return True
        return bool(self.lists.get(list_key, {}).get(kind))

    def watchlists_with(self, kind):
        """Watchlist ids that custom mode enables for `kind`."""
        if self.all_lists:
            return set()
        return {
            key.split(":", 1)[1].lower()
            for key, flags in self.lists.items()
            if key.startswith("watchlist:") and flags.get(kind)
        }


DEFAULT_SETTINGS = ListNotificationSettings()
UNAVAILABLE_SETTINGS = ListNotificationSettings(mode=CUSTOM, unavailable=True)


def parse_settings(raw):
    """Validate a stored settings document; anything unusable means "all lists"."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        return DEFAULT_SETTINGS
    if raw.get("mode") != CUSTOM:
        return DEFAULT_SETTINGS
    lists = raw.get("lists")
    if not isinstance(lists, dict) or len(lists) > MAX_LISTS:
        return DEFAULT_SETTINGS
    parsed = {}
    for key, flags in lists.items():
        if not isinstance(key, str) or not LIST_KEY.match(key) or not isinstance(flags, dict):
            return DEFAULT_SETTINGS
        if any(type(flags.get(kind, False)) is not bool for kind in KINDS):
            return DEFAULT_SETTINGS
        parsed[key.lower() if key.startswith("watchlist:") else key] = {
            kind: flags.get(kind, False) for kind in KINDS
        }
    return ListNotificationSettings(mode=CUSTOM, lists=parsed)


def config_list_key(config):
    """The list a monitor config came from; None for index configs (not list-based)."""
    group_id = str(config.get("raw_group_id") or config.get("group_id") or "").strip()
    if group_id == "admin_index":
        return None
    if group_id.startswith("watchlist_"):
        return f"watchlist:{group_id[len('watchlist_'):].lower()}"
    return f"group:{group_id}"


def filter_ma_configs(configs, settings):
    """Configs that may alert: enabled lists only, one config per ticker (no duplicate alerts).

    Group configs precede watchlist configs, so a stock in a group and a monitored
    watchlist keeps alerting under its group exactly as before.
    """
    result = []
    seen = set()
    for config in configs:
        key = config_list_key(config)
        if key is None:
            result.append(config)
            continue
        if not settings.enabled(key, "ma"):
            continue
        ticker = parameter_ticker_key(config.get("ticker"))
        if ticker in seen:
            continue
        seen.add(ticker)
        result.append(config)
    return result


def watchlist_symbols(definition, session_dates=None):
    """Members of a synced watchlist: manual symbols, or a rule list's latest result."""
    if not isinstance(definition, dict):
        return []
    if definition.get("kind") == "manual":
        symbols = definition.get("symbols")
        return [s for s in symbols if isinstance(s, str)] if isinstance(symbols, list) else []
    if session_dates is not None:
        members = rule_watchlist_snapshot(definition, session_dates)
        return [m.get("symbol") for m in members or [] if isinstance(m, dict) and isinstance(m.get("symbol"), str)]
    history = definition.get("history")
    if not isinstance(history, list) or not history or not isinstance(history[-1], dict):
        return []
    members = history[-1].get("members")
    if not isinstance(members, list):
        return []
    return [m.get("symbol") for m in members if isinstance(m, dict) and isinstance(m.get("symbol"), str)]


def drawing_allowed_tickers(settings, stocks, watchlist_rows, session_dates=None):
    """Normalized tickers whose drawing alerts may notify; None means every drawing."""
    if settings.all_lists:
        return None
    allowed = set()
    for stock in stocks or []:
        if not isinstance(stock, dict):
            continue
        group_id = str(stock.get("group_id") or "").strip()
        if group_id in NON_MEMBER_GROUPS:
            continue
        if settings.enabled(f"group:{group_id}", "drawing"):
            allowed.add(parameter_ticker_key(stock.get("ticker")))
    for row in watchlist_rows or []:
        if not isinstance(row, dict):
            continue
        list_id = str(row.get("id") or "").lower()
        if settings.enabled(f"watchlist:{list_id}", "drawing"):
            allowed.update(parameter_ticker_key(symbol) for symbol in watchlist_symbols(row.get("definition"), session_dates))
    return allowed


def filter_drawing_watchlist(watchlist, allowed):
    """Drop drawing entries of symbols no enabled list contains (state pruning keeps the full list)."""
    if watchlist is None or allowed is None:
        return watchlist
    from breakout_alert.drawing_alerts import DrawingWatchlist

    entries = [entry for entry in watchlist.entries if parameter_ticker_key(entry.symbol) in allowed]
    return DrawingWatchlist(
        entries=entries,
        row_count=watchlist.row_count,
        valid_tickers=watchlist.valid_tickers,
        line_count=sum(len(entry.lines) for entry in entries),
    )


# V2 is stored separately from the existing settings JSON. An older settings
# client must neither see it nor overwrite it by saving its V1 preferences.
MAX_MUTED = 500
V2_STOCK_KEY = re.compile(r"(?:[0-9]{4,6}[A-Z]?\.(?:TW|TWO)|[A-Z][A-Z0-9-]{0,14})")
UNIFIED_STATE_GROUP = "unified_lists"


def v2_stock_key(raw):
    if not isinstance(raw, str):
        return None
    key = parameter_ticker_key(raw)
    return key if V2_STOCK_KEY.fullmatch(key) else None


def parse_ready_v2_settings(raw, legacy_updated_at):
    """Return normalized V2 lists only when the staged revision is ready.

    `None` is a request to use legacy semantics, while `{}` is a valid
    opted-in setting with all stock notifications disabled.
    """
    if not isinstance(raw, dict) or raw.get("version") != 2:
        return None
    if (raw.get("ready") is not True or not isinstance(legacy_updated_at, str)
            or not legacy_updated_at or raw.get("legacyUpdatedAt") != legacy_updated_at):
        return None
    lists = raw.get("lists")
    if not isinstance(lists, dict) or len(lists) > MAX_LISTS:
        return None
    parsed = {}
    for key, flags in lists.items():
        if not isinstance(key, str) or not LIST_KEY.fullmatch(key) or not isinstance(flags, dict):
            return None
        key = key.lower() if key.startswith("watchlist:") else key
        if key in parsed or any(type(flags.get(kind)) is not bool for kind in KINDS):
            return None
        muted = flags.get("muted")
        if not isinstance(muted, list) or len(muted) > MAX_MUTED:
            return None
        muted_keys = {v2_stock_key(ticker) for ticker in muted}
        if None in muted_keys:
            return None
        parsed[key] = {**{kind: flags[kind] for kind in KINDS}, "muted": muted_keys}
    return parsed


def current_v2_watchlist_members(definition, session_dates):
    if not isinstance(definition, dict):
        return ()
    if definition.get("kind") == "manual":
        symbols = definition.get("symbols")
        return symbols if isinstance(symbols, list) else ()
    if definition.get("kind") != "rules":
        return ()
    market = definition.get("market")
    if market not in ("TW", "US"):
        return ()
    members = rule_watchlist_snapshot(definition, session_dates)
    if not isinstance(members, list):
        return ()
    return (key for m in members if isinstance(m, dict)
            and (key := v2_stock_key(m.get("symbol")))
            and (key.endswith((".TW", ".TWO")) == (market == "TW")))


def v2_allowed_tickers(lists, stocks, watchlist_rows, session_dates, *, owner=None):
    """Return the union per notification kind; a mute applies to one list only."""
    allowed = {kind: set() for kind in KINDS}

    def include(key, members):
        flags = lists.get(key)
        if flags is None:
            return
        tickers = {ticker for raw in members if (ticker := v2_stock_key(raw))}
        for kind in KINDS:
            if flags[kind]:
                allowed[kind].update(tickers - flags["muted"])

    # Group keys can be kept in a transitional parity fixture. Once migrated,
    # settings list only the copied watchlist keys; stale group rows do not opt in.
    for stock in stocks:
        if owner is not None and stock.get("line_user_id") != owner:
            continue
        group = str(stock.get("group_id") or "").strip()
        if group not in NON_MEMBER_GROUPS:
            include(f"group:{group}", [stock.get("ticker")])
    for row in watchlist_rows:
        if owner is not None and row.get("line_user_id") != owner:
            continue
        key = f"watchlist:{str(row.get('id') or '').lower()}"
        include(key, current_v2_watchlist_members(row.get("definition"), session_dates))
    return allowed


def v2_ma_configs(allowed, stocks, user_id, monitor_configs, legacy_settings):
    """One state/notification config per ticker, with genuinely configured 1D MAs."""
    periods = fixed_parameter_map(stocks, user_id)
    # Preserve the last V1 config lineage at cutover, not the identity of
    # whichever V2 list currently allows the ticker. New tickers use a stable key.
    legacy_configs = filter_ma_configs(monitor_configs, legacy_settings)
    kept = [config for config in legacy_configs if config_list_key(config) is None]
    anchors = {parameter_ticker_key(config["ticker"]): config for config in legacy_configs
               if config_list_key(config) is not None}
    for ticker in sorted(allowed & periods.keys()):
        config = anchors.get(ticker) or {
            "stock_id": None, "line_user_id": user_id,
            "group_id": UNIFIED_STATE_GROUP, "raw_group_id": UNIFIED_STATE_GROUP, "group_name": "清單",
            "ticker": ticker, "market": "TW" if ticker.endswith((".TW", ".TWO")) else "US",
            "is_dynamic_group": True,
        }
        kept.append({**config, "ma_list": periods[ticker]})
    return kept
