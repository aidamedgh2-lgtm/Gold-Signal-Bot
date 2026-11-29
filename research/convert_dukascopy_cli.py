"""Convert dukascopy-node M5 BID/ASK CSVs into the engine's UTC close-time OHLC inputs."""
import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median


def read_cli_csv(path):
    with open(path,newline="",encoding="utf-8-sig") as handle:
        rows=list(csv.DictReader(handle))
    result={}
    for row in rows:
        stamp=int(float(row["timestamp"]))
        opened=datetime.fromtimestamp(stamp/1000,tz=timezone.utc)
        result[opened]={"open":float(row["open"]),"high":float(row["high"]),
                        "low":float(row["low"]),"close":float(row["close"])}
    return result


def combine_bid_ask(bid,ask,spread_fallback=0.25,slippage_per_side=0.05):
    times=sorted(set(bid)&set(ask))
    paired_spreads=[]
    bars=[]
    for stamp in sorted(bid):
        b=bid[stamp]
        a=ask.get(stamp)
        if a:
            for key in ("open","high","low","close"):
                if a[key]<b[key]:
                    raise ValueError(f"Ask below bid for {key} at {stamp.isoformat()}")
            paired_spreads.append(((a["open"]-b["open"])+(a["close"]-b["close"]))/2)
            price={key:(a[key]+b[key])/2 for key in ("open","high","low","close")}
        else:
            price=b
        bars.append({"time":(stamp+timedelta(minutes=5)).isoformat().replace("+00:00","Z"),
                     **price})
    if not bars:
        raise ValueError("No BID M5 candles")
    spread=median(paired_spreads) if paired_spreads else spread_fallback
    costs={"source":"Dukascopy XAUUSD M5 BID/ASK open/close spread proxy" if paired_spreads else "Dukascopy XAUUSD M5 BID with explicit full-spread fallback",
           "paired_spread_observations":len(paired_spreads),
           "median_full_spread_price_units":spread,
           "spread_fallback_price_units":spread_fallback,
           "slippage_assumption_per_side":slippage_per_side,
           "recommended_cost_per_side":spread/2+slippage_per_side,
           "note":"Spread is median of mean open/close ASK-BID differences. Slippage is an explicit assumption, not HFM historical execution."}
    return bars,costs


def resample(m5,minutes):
    count=minutes//5
    buckets={}
    for bar in m5:
        close=datetime.fromisoformat(bar["time"].replace("Z","+00:00"))
        opened=close-timedelta(minutes=5)
        epoch=int(opened.timestamp())
        seconds=minutes*60
        start=datetime.fromtimestamp((epoch//seconds)*seconds,tz=timezone.utc)
        buckets.setdefault(start,[]).append((opened,bar))
    out=[]
    for start,items in sorted(buckets.items()):
        items.sort(key=lambda x:x[0])
        if len(items)!=count:
            continue
        expected=[start+timedelta(minutes=5*i) for i in range(count)]
        if [x[0] for x in items]!=expected:
            continue
        rows=[x[1] for x in items]
        out.append({"time":(start+timedelta(minutes=minutes)).isoformat().replace("+00:00","Z"),
                    "open":rows[0]["open"],"high":max(x["high"] for x in rows),
                    "low":min(x["low"] for x in rows),"close":rows[-1]["close"]})
    return out


def write_csv(path,bars):
    with path.open("w",newline="",encoding="utf-8") as handle:
        writer=csv.DictWriter(handle,fieldnames=["time","open","high","low","close"])
        writer.writeheader()
        writer.writerows(bars)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--bid",required=True)
    parser.add_argument("--ask",required=True)
    parser.add_argument("--out",default="research-data")
    parser.add_argument("--spread-fallback",type=float,default=0.25)
    parser.add_argument("--slippage-per-side",type=float,default=0.05)
    args=parser.parse_args()
    out=Path(args.out)
    out.mkdir(parents=True,exist_ok=True)
    bid,ask=read_cli_csv(args.bid),read_cli_csv(args.ask)
    m5,costs=combine_bid_ask(bid,ask,args.spread_fallback,args.slippage_per_side)
    frames={"M5":m5,"M15":resample(m5,15),"H1":resample(m5,60),"H4":resample(m5,240)}
    for name,bars in frames.items():
        if len(bars)<100:
            raise RuntimeError(f"Insufficient complete {name} bars: {len(bars)}")
        write_csv(out/f"XAUUSD_{name}.csv",bars)
        print(f"{name}: {len(bars)} complete candles; {bars[0]['time']} -> {bars[-1]['time']}")
    coverage={"provider":"Dukascopy via dukascopy-node","symbol":"XAUUSD","source_resolution":"M5 BID/ASK",
              "bid_candles":len(bid),"ask_candles":len(ask),"paired_candles":len(set(bid)&set(ask)),
              "first_close_utc":m5[0]["time"],"last_close_utc":m5[-1]["time"]}
    (out/"costs.json").write_text(json.dumps(costs,indent=2),encoding="utf-8")
    (out/"coverage.json").write_text(json.dumps(coverage,indent=2),encoding="utf-8")
    print(json.dumps({"coverage":coverage,"costs":costs},indent=2))


if __name__=="__main__":
    main()
