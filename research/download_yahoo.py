"""Keyless 30-day Yahoo Finance XAUUSD=X intraday data fallback.

Yahoo timestamps are bar-open UTC times. We convert to close timestamps and
resample complete M15/H1/H4 buckets from the same M5 source.
"""
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SYMBOL="XAUUSD=X"


def fetch_chart():
    params=urllib.parse.urlencode({"range":"30d","interval":"5m","events":"history"})
    last=None
    for host in ("query2.finance.yahoo.com","query1.finance.yahoo.com"):
        url=f"https://{host}/v8/finance/chart/{urllib.parse.quote(SYMBOL,safe='')}?{params}"
        req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0 (compatible; GoldResearch/1.0)","Accept":"application/json"})
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req,timeout=25) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last=exc
                if exc.code not in (429,500,502,503,504):
                    break
            except (TimeoutError,OSError) as exc:
                last=exc
            if attempt==0:
                time.sleep(2)
    raise RuntimeError(f"Yahoo intraday chart unavailable: {last}")


def parse_chart(payload):
    chart=payload.get("chart",{})
    if chart.get("error"):
        raise RuntimeError(f"Yahoo chart error: {chart['error']}")
    results=chart.get("result") or []
    if not results:
        raise RuntimeError("Yahoo returned no XAUUSD=X chart result")
    item=results[0]
    timestamps=item.get("timestamp") or []
    quote=item["indicators"]["quote"][0]
    bars=[]
    for i,stamp in enumerate(timestamps):
        values=[quote[k][i] for k in ("open","high","low","close")]
        if any(v is None for v in values):
            continue
        opened=datetime.fromtimestamp(stamp,tz=timezone.utc)
        closed=opened+timedelta(minutes=5)
        bars.append({"time":closed.isoformat().replace("+00:00","Z"),
                     "open":float(values[0]),"high":float(values[1]),
                     "low":float(values[2]),"close":float(values[3])})
    bars.sort(key=lambda x:x["time"])
    if len(bars)<1000:
        raise RuntimeError(f"Yahoo returned only {len(bars)} usable M5 bars")
    return bars,item.get("meta",{})


def resample_from_m5(m5, timeframe_minutes):
    count=timeframe_minutes//5
    buckets={}
    for bar in m5:
        close=datetime.fromisoformat(bar["time"].replace("Z","+00:00"))
        opened=close-timedelta(minutes=5)
        epoch=int(opened.timestamp())
        bucket_seconds=timeframe_minutes*60
        start=datetime.fromtimestamp((epoch//bucket_seconds)*bucket_seconds,tz=timezone.utc)
        buckets.setdefault(start,[]).append((opened,bar))
    output=[]
    for start,items in sorted(buckets.items()):
        items.sort(key=lambda x:x[0])
        if len(items)!=count:
            continue
        expected=[start+timedelta(minutes=5*i) for i in range(count)]
        if [x[0] for x in items]!=expected:
            continue
        rows=[x[1] for x in items]
        output.append({"time":(start+timedelta(minutes=timeframe_minutes)).isoformat().replace("+00:00","Z"),
                       "open":rows[0]["open"],"high":max(x["high"] for x in rows),
                       "low":min(x["low"] for x in rows),"close":rows[-1]["close"]})
    return output


def write_csv(path,bars):
    with path.open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=["time","open","high","low","close"])
        writer.writeheader()
        writer.writerows(bars)


def main():
    out=Path(os.environ.get("DATA_OUTPUT","research-data"))
    out.mkdir(parents=True,exist_ok=True)
    m5,meta=parse_chart(fetch_chart())
    for name,minutes in (("M5",5),("M15",15),("H1",60),("H4",240)):
        bars=m5 if minutes==5 else resample_from_m5(m5,minutes)
        if len(bars)<100:
            raise RuntimeError(f"Insufficient complete {name} bars: {len(bars)}")
        write_csv(out/f"XAUUSD_{name}.csv",bars)
        print(f"{name}: {len(bars)} complete candles; {bars[0]['time']} -> {bars[-1]['time']}")
    spread=float(os.environ.get("SPREAD_FALLBACK","0.25"))
    slippage=float(os.environ.get("SLIPPAGE_PER_SIDE","0.05"))
    costs={"source":"Yahoo Finance XAUUSD=X M5; no historical bid/ask spread available",
           "spread_cost_per_side":spread/2,"spread_assumption_full_price_units":spread,
           "slippage_assumption_per_side":slippage,
           "recommended_cost_per_side":spread/2+slippage,
           "note":"Explicit fallback assumptions only; not broker-observed spread or HFM XAUUSDc execution."}
    coverage={"provider":"Yahoo Finance chart endpoint","symbol":SYMBOL,"source_resolution":"M5",
              "candles":len(m5),"first_close_utc":m5[0]["time"],"last_close_utc":m5[-1]["time"],
              "timezone":meta.get("exchangeTimezoneName","provider UTC timestamps normalized to UTC")}
    (out/"costs.json").write_text(json.dumps(costs,indent=2),encoding="utf-8")
    (out/"coverage.json").write_text(json.dumps(coverage,indent=2),encoding="utf-8")
    print(json.dumps({"coverage":coverage,"costs":costs},indent=2))


if __name__=="__main__":
    main()
