"""Download closed XAU/USD OHLC bars from Twelve Data for research only."""
import csv
import os
import time
import urllib.parse
import urllib.request
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE="https://api.twelvedata.com/time_series"
SYMBOL="XAU/USD"
FRAMES={"M5":("5min",5),"M15":("15min",15),"H1":("1h",60),"H4":("4h",240)}


def fetch_frame(key, interval, minutes, days, output_dir):
    now=datetime.now(timezone.utc)
    start=now-timedelta(days=days)
    end=now
    rows={}
    pages=0
    while end>start and pages<12:
        params=urllib.parse.urlencode({
            "symbol":SYMBOL,"interval":interval,"outputsize":5000,
            "timezone":"UTC","order":"desc",
            "end_date":end.strftime("%Y-%m-%d %H:%M:%S"),
            "apikey":key,"format":"JSON"
        })
        request=urllib.request.Request(BASE+"?"+params,headers={"User-Agent":"Gold-Liquidity-Research/1.0"})
        with urllib.request.urlopen(request,timeout=45) as response:
            payload=json.loads(response.read().decode("utf-8"))
        pages+=1
        if "values" not in payload:
            message=payload.get("message","provider returned no values")
            raise RuntimeError(f"{key} Twelve Data request failed: {message}")
        values=payload["values"]
        if not values:
            break
        parsed=[]
        for item in values:
            opened=datetime.strptime(item["datetime"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            closed=opened+timedelta(minutes=minutes)
            if opened<start or closed>now:
                continue
            parsed.append((opened,closed,item))
        for opened,closed,item in parsed:
            stamp=closed.isoformat().replace("+00:00","Z")
            rows[stamp]={"time":stamp,**{k:float(item[k]) for k in ("open","high","low","close")}}
        oldest=datetime.strptime(values[-1]["datetime"],"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        if oldest<=start:
            break
        if len(values)<5000:
            raise RuntimeError(f"{interval}: provider history begins at {oldest.isoformat()}, requested {start.isoformat()}")
        end=oldest-timedelta(seconds=1)
        time.sleep(8.5)
    if not rows:
        raise RuntimeError(f"{interval}: no closed bars returned")
    ordered=[rows[k] for k in sorted(rows)]
    first=datetime.fromisoformat(ordered[0]["time"].replace("Z","+00:00"))
    if first>start+timedelta(days=2):
        raise RuntimeError(f"{interval}: incomplete coverage; first candle close {first.isoformat()}, requested start {start.isoformat()}")
    path=output_dir/f"XAUUSD_{key}.csv"
    with path.open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=["time","open","high","low","close"])
        writer.writeheader()
        writer.writerows(ordered)
    print(f"{key}: {len(ordered)} candles; {ordered[0]['time']} -> {ordered[-1]['time']}")
    return path


def main():
    key=os.environ.get("TWELVEDATA_API_KEY","").strip()
    if not key:
        raise SystemExit("TWELVEDATA_API_KEY secret is missing")
    days=int(os.environ.get("BACKTEST_DAYS","30"))
    if not 7<=days<=90:
        raise SystemExit("BACKTEST_DAYS must be between 7 and 90")
    out=Path(os.environ.get("DATA_OUTPUT","research-data"))
    out.mkdir(parents=True,exist_ok=True)
    for i,(frame,(interval,minutes)) in enumerate(FRAMES.items()):
        fetch_frame(frame,interval,minutes,days,out)
        if i<len(FRAMES)-1:
            time.sleep(8.5)


if __name__=="__main__":
    main()
