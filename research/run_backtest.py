"""Command-line runner for the isolated XAU/USD liquidity A/B research."""
import argparse
import csv
import json
from pathlib import Path

from liquidity_intraday import load_ohlc_csv, run_ab_backtest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--m5", required=True)
    parser.add_argument("--m15", required=True)
    parser.add_argument("--h1", required=True)
    parser.add_argument("--h4", required=True)
    parser.add_argument("--cost-per-side", type=float, default=0.0,
                        help="assumed execution cost per side in XAU price units")
    parser.add_argument("--min-net-rr", type=float, default=2.0)
    parser.add_argument("--out", default="research-output")
    args = parser.parse_args()
    data = {tf: load_ohlc_csv(getattr(args,tf.lower())) for tf in ("M5","M15","H1","H4")}
    result = run_ab_backtest(data["M5"],data["M15"],data["H1"],data["H4"],
                             cost_per_side=args.cost_per_side,min_net_rr=args.min_net_rr)
    out = Path(args.out)
    out.mkdir(parents=True,exist_ok=True)
    (out/"report.json").write_text(json.dumps(result,indent=2,default=str),encoding="utf-8")
    with (out/"trades.csv").open("w",newline="",encoding="utf-8") as handle:
        fields=["split","variant","signal_time","entry_time","exit_time","direction",
                "entry","stop","target","exit_reason","gross_r","net_r"]
        writer=csv.DictWriter(handle,fieldnames=fields)
        writer.writeheader()
        for split,variants in result["splits"].items():
            for variant,detail in variants.items():
                for trade in detail["trades"]:
                    writer.writerow({"split":split,"variant":variant,
                                     **{k:trade.get(k) for k in fields if k not in ("split","variant")}})
    print(json.dumps({"report":str(out/"report.json"),"trades":str(out/"trades.csv"),
                      "splits":{k:{v:x["metrics"] for v,x in d.items()}
                                for k,d in result["splits"].items()},
                      "cost_sensitivity":result["cost_sensitivity"],\n                      "cost_aware_selection":result["cost_aware_selection"]},indent=2,default=str))


if __name__ == "__main__":
    main()
