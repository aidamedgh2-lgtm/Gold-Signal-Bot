"""Download Dukascopy XAUUSD bid/ask M1 candles and resample closed OHLC bars.

Dukascopy daily minute-candle BI5 records are LZMA-compressed 24-byte
big-endian records: seconds, open, close, low, high, volume. XAUUSD price
scale is 1000. Bid and ask feeds are combined to estimate spread; volume is
not used as global gold volume.
"""
import csv
import json
import lzma
import os
import struct
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median

BASE="https://datafeed.dukascopy.com/datafeed/XAUUSD"
RECORD=struct.Struct(">IIIIIf")
SCALE=1000
FRAMES={"M5":5,"M15":15,"H1":60,"H4":240}


def decode_bi5(compressed, day):
    raw=lzma.decompress(compressed)
    if len(raw)%RECORD.size:
        raise ValueError("Corrupt BI5 file: invalid record byte count")
    base=datetime(day.year,day.month,day.day,tzinfo=timezone.utc)
    result={}
    for offset in range(0,len(raw),RECORD.size):
        seconds,op,cl,lo,hi,volume=RECORD.unpack_from(raw,offset)
        stamp=base+timedelta(seconds=seconds)
        result[stamp]={"open":op/SCALE,"close":cl/SCALE,"low":lo/SCALE,
                       "high":hi/SCALE,"volume":float(volume)}
    return result


def fetch_side(day, side, attempts=5):
    url=f"{BASE}/{day.year}/{day.month-1:02d}/{day.day:02d}/{side}_candles_min_1.bi5"
    req=urllib.request.Request(url,headers={"User-Agent":"Gold-Liquidity-Research/1.0"})
    last_error=None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(req,timeout=45) as response:
                compressed=response.read()
            last_error=None
            break
        except urllib.error.HTTPError as exc:
            if exc.code==404:
                return {}
            last_error=exc
            if exc.code not in (429,500,502,503,504):
                raise RuntimeError(f"Dukascopy {side} HTTP {exc.code} for {day.isoformat()}") from exc
        except (TimeoutError, OSError) as exc:
            last_error=exc
        if attempt<attempts-1:
            time.sleep(2**(attempt+1))
    if last_error is not None:
        raise RuntimeError(f"Dukascopy {side} unavailable after retries for {day.isoformat()}: {last_error}") from last_error
    if not compressed:
        return {}
    return decode_bi5(compressed,day)


def aggregate(minute_bars, minutes):
    buckets=defaultdict(list)
    for bar in minute_bars:
        # time is M1 candle OPEN; all buckets align to UTC clock boundaries.
        stamp=datetime.fromisoformat(bar["open_time"].replace("Z","+00:00"))
        bucket=stamp.replace(minute=(stamp.minute//minutes)*minutes,second=0,microsecond=0)
        buckets[bucket].append(bar)
    output=[]
    for start,items in sorted(buckets.items()):
        items.sort(key=lambda x:x["open_time"])
        if len(items)!=minutes:
            continue
        expected=[start+timedelta(minutes=i) for i in range(minutes)]
        actual=[datetime.fromisoformat(x["open_time"].replace("Z","+00:00")) for x in items]
        if actual!=expected:
            continue
        output.append({
            "time":(start+timedelta(minutes=minutes)).isoformat().replace("+00:00","Z"),
            "open":items[0]["open"],"high":max(x["high"] for x in items),
            "low":min(x["low"] for x in items),"close":items[-1]["close"]})
    return output


def write_csv(path, bars):
    with path.open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=["time","open","high","low","close"])
        writer.writeheader()
        writer.writerows(bars)


def main():
    days=int(os.environ.get("BACKTEST_DAYS","30"))
    if not 7<=days<=90:
        raise SystemExit("BACKTEST_DAYS must be between 7 and 90")
    today=datetime.now(timezone.utc).date()
    first=today-timedelta(days=days)
    last=today-timedelta(days=1)  # exclude the incomplete current UTC day
    out=Path(os.environ.get("DATA_OUTPUT","research-data"))
    out.mkdir(parents=True,exist_ok=True)
    minute=[]
    spreads=[]
    ask_feed_enabled=True
    day=first
    while day<=last:
        bid=fetch_side(day,"BID")
        ask={}
        if bid and ask_feed_enabled:
            try:
                ask=fetch_side(day,"ASK",attempts=3)
                if not ask:
                    ask_feed_enabled=False
            except RuntimeError as exc:
                ask_feed_enabled=False
                print(f"ASK feed unavailable for {day.isoformat()}; using BID candles and documented spread fallback ({exc})")
        for stamp,b in sorted(bid.items()):
            a=ask.get(stamp)
            if a is not None:
                if a["open"]<b["open"] or a["close"]<b["close"]:
                    raise ValueError(f"Ask below bid at {stamp.isoformat()}")
                open_spread=a["open"]-b["open"]
                close_spread=a["close"]-b["close"]
                spreads.append((open_spread+close_spread)/2)
            minute.append({
                "open_time":stamp.isoformat().replace("+00:00","Z"),
                "open":b["open"],"high":b["high"],"low":b["low"],"close":b["close"]})
        day+=timedelta(days=1)
    minute.sort(key=lambda x:x["open_time"])
    if len(minute)<days*24*20:
        raise RuntimeError(f"Insufficient paired bid/ask minute history: {len(minute)} M1 bars for {days} requested days")
    for name,minutes in FRAMES.items():
        bars=aggregate(minute,minutes)
        if len(bars)<100:
            raise RuntimeError(f"Insufficient {name} candles after complete-bucket resampling: {len(bars)}")
        write_csv(out/f"XAUUSD_{name}.csv",bars)
        print(f"{name}: {len(bars)} complete candles; {bars[0]['time']} -> {bars[-1]['time']}")
    spread_fallback=float(os.environ.get("SPREAD_FALLBACK","0.25"))
    median_spread=median(spreads) if spreads else spread_fallback
    spread_source="measured from paired BID/ASK M1 open/close candles" if spreads else "fallback full-spread assumption; ASK history unavailable"
    slippage=float(os.environ.get("SLIPPAGE_PER_SIDE","0.05"))
    costs={"source":"Dukascopy XAUUSD BID M1 candles; "+spread_source,
           "median_estimated_spread_price_units":median_spread,
           "paired_spread_observations":len(spreads),
           "spread_fallback_price_units":spread_fallback,
           "spread_cost_per_side":median_spread/2,
           "slippage_assumption_per_side":slippage,
           "recommended_cost_per_side":median_spread/2+slippage,
           "note":"Spread estimated from mean of minute open/close ask-bid differences; slippage is an explicit assumption, not historical broker execution."}
    (out/"costs.json").write_text(json.dumps(costs,indent=2),encoding="utf-8")
    coverage={"provider":"Dukascopy","symbol":"XAUUSD","source_resolution":"M1 BID candles",
              "requested_days":days,"first_utc_day":first.isoformat(),"last_utc_day":last.isoformat(),
              "paired_m1_bars":len(minute),"first_m1_open":minute[0]["open_time"],
              "last_m1_open":minute[-1]["open_time"],"median_spread":median_spread}
    (out/"coverage.json").write_text(json.dumps(coverage,indent=2),encoding="utf-8")
    print(json.dumps({"coverage":coverage,"costs":costs},indent=2))


if __name__=="__main__":
    main()
