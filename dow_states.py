"""Compatibility alias for stock_screener.market.dow_states."""

import sys

from stock_screener.market import dow_states as _implementation

if __name__ != "__main__":
    # Both import paths must share module state, including patches by callers.
    sys.modules[__name__] = _implementation
