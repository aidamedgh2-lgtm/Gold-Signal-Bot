"""Fetch XAU/USD M5 OHLC from Twelve Data with chronological pagination.

The endpoint provides spot OHLC only; no consolidated gold volume or historical
bid/ask spread is inferred. M15/H1/H4 are resampled from the same M5 feed.
"""
import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API="https://api.twelvedata.com/time_series"
SYMBOL="XAU/USD"
INTERVAL="5min"
STEP=timedelta(minutes=5)


def parse_values(values, now):
    bars=[]
    for row in values:
        opened=datetime.strptime(row["datetime"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        closed=opened+STEP
        if closed>now:
            continue
        o,h,l,c=(float(row[k]) for k in ("open","high","low","close"))
        bars.append({"time":closed.isoformat().replace("+00:00","Z"),
                     "open":o,"high":h,"low":l,"close":c})
    return bars


def request_page(key,start,end):
    params=urllib.parse.urlencode({
        "symbol":SYMBOL,"interval":INTERVAL,"start_date":start.strftime("%Y-%m-%d %H:%M:%S"),
        "end_date":end.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone":"UTC","order":"asc","apikey":key,"format":"JSON"})
    req=urllib.request.Request(API+"?"+params,headers={"User-Agent":"Gold-Liquidity-Research/1.0"})
    with urllib.request.urlopen(req,timeout=35) as response:
        payload=json.loads(response.read().decode("utf-8"))
    if "values" not in payload:
        raise RuntimeError(f"Twelve Data M5 error: {payload.get('message') or payload.get('code') or 'no values'}")
    return payload["values"]


def download_m5(key,days=30,end_time=None):
    cutoff=datetime.now(timezone.utc)
    end=end_time or cutoff
    start=(end-timedelta(days=days)).replace(second=0,microsecond=0)
    end=end.replace(second=0,microsecond=0)
    cursor=start
    collected={}
    pages=0
    chunk=timedelta(days=10)
    while cursor<end:
        chunk_end=min(cursor+chunk,end)
        values=request_page(key,cursor,chunk_end)
        pages+=1
        for bar in parse_values(values,end):
            stamp=datetime.fromisoformat(bar["time"].replace("Z","+00:00"))
            opened=stamp-STEP
            if cursor<=opened<chunk_end:
                collected[bar["time"]]=bar
        cursor=chunk_end
        if cursor<end:
            time.sleep(8.5)
    bars=[collected[k] for k in sorted(collected)]
    minimum=max(3000,int(days*288*0.50))
    if len(bars)<minimum:
        raise RuntimeError(f"Only {len(bars)} closed M5 bars returned across {pages} date windows; minimum expected {minimum}")
    first=datetime.fromisoformat(bars[0]["time"].replace("Z","+00:00"))
    last=datetime.fromisoformat(bars[-1]["time"].replace("Z","+00:00"))
    if first>start+timedelta(days=2):
        raise RuntimeError(f"Incomplete M5 history: first close {first.isoformat()} after requested {start.isoformat()}")
    if last<end-timedelta(days=3):
        raise RuntimeError(f"Incomplete M5 history: last close {last.isoformat()} before requested end {end.isoformat()}")
    return bars,{"provider":"Twelve Data","symbol":SYMBOL,"interval":"5min",
                 "pages":pages,"requested_days":days,"requested_start_utc":start.isoformat(),
                 "requested_end_utc":end.isoformat(),"candles":len(bars),
                 "first_close_utc":bars[0]["time"],"last_close_utc":bars[-1]["time"],
                 "volume_available":False,
                 "note":"Spot OHLC only. No global gold volume or historical bid/ask spread."}


def write_csv(path,bars):
    with path.open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=["time","open","high","low","close"])
        writer.writeheader()
        writer.writerows(bars)


def main():
    key=os.environ.get("TWELVEDATA_API_KEY","").strip()
    if not key:
        raise SystemExit("TWELVEDATA_API_KEY secret is missing")
    days=int(os.environ.get("BACKTEST_DAYS","30"))
    if not 7<=days<=365:
        raise SystemExit("BACKTEST_DAYS must be between 7 and 365")
    end_text=os.environ.get("BACKTEST_END_DATE","").strip()
    end_time=datetime.strptime(end_text,"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if end_text else None
    out=Path(os.environ.get("DATA_OUTPUT","research-data"))
    out.mkdir(parents=True,exist_ok=True)
    m5,coverage=download_m5(key,days,end_time)
    from convert_dukascopy_cli import resample
    frames={"M5":m5,"M15":resample(m5,15),"H1":resample(m5,60),"H4":resample(m5,240)}
    for name,bars in frames.items():
        if len(bars)<100:
            raise RuntimeError(f"Insufficient complete {name} bars: {len(bars)}")
        write_csv(out/f"XAUUSD_{name}.csv",bars)
        print(f"{name}: {len(bars)} complete candles; {bars[0]['time']} -> {bars[-1]['time']}")
    spread=float(os.environ.get("SPREAD_FALLBACK","0.25"))
    slippage=float(os.environ.get("SLIPPAGE_PER_SIDE","0.05"))
    costs={"source":"Explicit execution-cost fallback; Twelve Data has no historical bid/ask in this endpoint",
           "spread_assumption_full_price_units":spread,"spread_cost_per_side":spread/2,
           "slippage_assumption_per_side":slippage,
           "recommended_cost_per_side":spread/2+slippage,
           "note":"Assumptions only; not measured HFM historical spread or commission."}
    (out/"coverage.json").write_text(json.dumps(coverage,indent=2),encoding="utf-8")
    (out/"costs.json").write_text(json.dumps(costs,indent=2),encoding="utf-8")
    print(json.dumps({"coverage":coverage,"costs":costs},indent=2))


if __name__=="__main__":
    main()
