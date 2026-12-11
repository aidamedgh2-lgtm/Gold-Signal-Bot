"""Validated local cache for immutable historical OHLC snapshots."""
import datetime as dt
import json
import math
from pathlib import Path

CACHE_VERSION = 1
FIELDS = ("open", "high", "low", "close")


def _parse_time(value):
    stamp = dt.datetime.fromisoformat(value)
    return stamp.replace(tzinfo=dt.timezone.utc) if stamp.tzinfo is None else stamp.astimezone(dt.timezone.utc)


def validate_bars(bars):
    if not isinstance(bars, list) or len(bars) < 20:
        return False
    previous = None
    for bar in bars:
        if not isinstance(bar, dict) or "time" not in bar:
            return False
        try:
            stamp = _parse_time(bar["time"])
            values = [float(bar[field]) for field in FIELDS]
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        if not all(math.isfinite(value) for value in values):
            return False
        opening, high, low, close = values
        if high < max(opening, close, low) or low > min(opening, close, high):
            return False
        if previous is not None and stamp <= previous:
            return False
        previous = stamp
    return True


def load_snapshot(path, *, interval, required_start, latest_allowed_age, now):
    path = Path(path)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("cache_version") != CACHE_VERSION or payload.get("provider") != "twelvedata":
            return None
        if payload.get("symbol") != "XAU/USD" or payload.get("interval") != interval:
            return None
        bars = payload.get("bars")
        if not validate_bars(bars):
            return None
        first = _parse_time(bars[0]["time"])
        last = _parse_time(bars[-1]["time"])
        if first > required_start + dt.timedelta(days=3):
            return None
        if last > now or now - last > latest_allowed_age:
            return None
        if last < required_start:
            return None
        return bars
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def save_snapshot(path, *, interval, bars, fetched_at):
    if not validate_bars(bars):
        raise ValueError("Refusing to cache invalid or incomplete OHLC history")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "cache_version": CACHE_VERSION,
        "provider": "twelvedata",
        "symbol": "XAU/USD",
        "interval": interval,
        "fetched_at_utc": fetched_at.astimezone(dt.timezone.utc).isoformat(),
        "from_utc": bars[0]["time"],
        "to_utc": bars[-1]["time"],
        "bar_count": len(bars),
        "bars": bars,
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)
