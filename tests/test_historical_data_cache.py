import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from services.historical_data_cache import load_snapshot, save_snapshot, validate_bars


class HistoricalDataCacheTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 12, 5, 18, tzinfo=dt.timezone.utc)
        self.bars = [
            {"time": (self.now - dt.timedelta(minutes=15 * (30-i))).strftime("%Y-%m-%d %H:%M:%S"),
             "open": 2600.0, "high": 2602.0, "low": 2598.0, "close": 2601.0}
            for i in range(30)
        ]

    def test_save_and_reuse_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "m15.json"
            save_snapshot(path, interval="15min", bars=self.bars, fetched_at=self.now)
            loaded = load_snapshot(
                path, interval="15min",
                required_start=self.now - dt.timedelta(days=1),
                latest_allowed_age=dt.timedelta(days=1), now=self.now,
            )
            self.assertEqual(loaded, self.bars)

    def test_rejects_stale_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "m15.json"
            save_snapshot(path, interval="15min", bars=self.bars, fetched_at=self.now)
            self.assertIsNone(load_snapshot(
                path, interval="15min",
                required_start=self.now - dt.timedelta(days=1),
                latest_allowed_age=dt.timedelta(minutes=20),
                now=self.now + dt.timedelta(hours=2),
            ))

    def test_rejects_corrupt_or_wrong_interval_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "m15.json"
            save_snapshot(path, interval="15min", bars=self.bars, fetched_at=self.now)
            self.assertIsNone(load_snapshot(
                path, interval="1h", required_start=self.now-dt.timedelta(days=1),
                latest_allowed_age=dt.timedelta(days=1), now=self.now,
            ))
            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(load_snapshot(
                path, interval="15min", required_start=self.now-dt.timedelta(days=1),
                latest_allowed_age=dt.timedelta(days=1), now=self.now,
            ))

    def test_rejects_invalid_ohlc(self):
        bad = [dict(x) for x in self.bars]
        bad[4]["high"] = 1.0
        self.assertFalse(validate_bars(bad))


if __name__ == "__main__":
    unittest.main()
