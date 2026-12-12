"""
Environment reading that survives GitHub Actions.

THE TRAP: a workflow line like `BTCTREND_ASSETS: ${{ vars.BTCTREND_ASSETS }}`
does not leave the variable unset when the repo variable is missing — it sets
it to the EMPTY STRING. `os.environ.get("BTCTREND_ASSETS", "BTC")` then returns
"", the default never applies, and the asset list parses to [].

That is exactly what happened to the first live runs of this strategy: every
daily check evaluated ZERO assets and reported "nothing to do today", which is
indistinguishable from a working book sitting correctly in cash. Nothing failed,
nothing errored, and it would have stayed that way through any buy signal.

So every setting in this package is read through env(), which treats empty and
whitespace-only exactly like absent.
"""
from __future__ import annotations

import os


def env(name: str, default: str = "") -> str:
    """os.environ.get, except an empty or blank value counts as unset."""
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def env_list(name: str, default: str) -> list[str]:
    """Comma-separated, upper-cased, blanks dropped — never silently empty when a
    default exists."""
    return [p.strip().upper() for p in env(name, default).split(",") if p.strip()]
