"""Strategy contract for crypto_bt.

Every strategy module exposes a function with the signature:

    signals(df: pd.DataFrame, **params) -> pd.Series

Contract:
- Input ``df`` is a validated OHLCV DataFrame indexed by ``open_time`` (UTC).
- Output is a ``pd.Series`` of integer values in ``{0, 1}`` indexed identically
  to ``df`` (0 = flat / USDT, 1 = long).
- No look-ahead: the value at index ``t`` must depend ONLY on rows up to and
  including ``t``. It represents the target position for ``t + 1`` (executed at
  ``open[t + 1]`` by ``engine.run``).
"""
