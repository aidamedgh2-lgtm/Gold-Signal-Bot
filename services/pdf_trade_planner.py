"""Deterministic entry/stop/target planning plus the unchanged six PDF scores."""
from __future__ import annotations
from typing import Any

def _finite_price(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int,float)):
        raise ValueError(f"{field} must be numeric")
    result=float(value)
    if not (result==result and abs(result)!=float("inf")): raise ValueError(f"{field} must be finite")
    return result

def score_pdf_zone(zone: dict[str,Any], opposing_zone: dict[str,Any]|None) -> dict[str,Any]:
    required=("direction","low","high","departure_points","mtf_points","visit_points","approach_points","visits","duration_d1","duration_h4","planned_entry","planned_stop")
    missing=[k for k in required if k not in zone or zone[k] is None]
    if missing: return {"status":"incomplete","unknown":missing,"score":None}
    direction=zone["direction"]
    if direction not in ("DEMAND","SUPPLY"): raise ValueError("direction must be DEMAND or SUPPLY")
    low,high=_finite_price(zone["low"],"low"),_finite_price(zone["high"],"high")
    entry,stop=_finite_price(zone["planned_entry"],"planned_entry"),_finite_price(zone["planned_stop"],"planned_stop")
    if not low<high: raise ValueError("zone low must be below zone high")
    if direction=="DEMAND" and stop>=low: raise ValueError("demand stop must be below zone")
    if direction=="SUPPLY" and stop<=high: raise ValueError("supply stop must be above zone")
    departure,mtf=zone["departure_points"],zone["mtf_points"]
    visits,vp,approach=zone["visits"],zone["visit_points"],zone["approach_points"]
    for name,value,allowed in (("departure_points",departure,(0,1,2)),("mtf_points",mtf,(0,1,2)),("visit_points",vp,(0,1,2)),("approach_points",approach,(0,1))):
        if isinstance(value,bool) or value not in allowed: raise ValueError(f"{name} outside PDF scoring scale")
    if isinstance(visits,bool) or not isinstance(visits,int) or visits<0: raise ValueError("visits must be non-negative integer")
    if vp!=(2 if visits<=1 else 1 if visits==2 else 0): raise ValueError("visit_points contradict visit count")
    d1,h4=zone["duration_d1"],zone["duration_h4"]
    if any(isinstance(v,bool) or not isinstance(v,int) or v<0 for v in (d1,h4)): raise ValueError("duration counts must be non-negative integers")
    if (d1<=4)!=(h4<=4): return {"status":"incomplete","unknown":["duration_d1_h4_disagree"],"score":None}
    duration_points=1 if d1<=4 else 0
    if not isinstance(opposing_zone,dict): return {"status":"incomplete","unknown":["opposing_zone"],"score":None}
    if opposing_zone.get("direction")!=("SUPPLY" if direction=="DEMAND" else "DEMAND"): raise ValueError("opposing zone direction invalid")
    target=_finite_price(opposing_zone.get("low" if direction=="DEMAND" else "high"),"target")
    risk=entry-stop if direction=="DEMAND" else stop-entry
    reward=target-entry if direction=="DEMAND" else entry-target
    if risk<=0 or reward<=0: return {"status":"ineligible","reason":"entry_stop_or_target_wrong_side","score":None}
    rr=reward/risk
    # The approved PDF execution rule is a hard gate: setups below 1:2
    # must be rejected, not merely awarded zero R:R points.
    if rr < 2:
        return {"status":"reject","reason":"risk_reward_below_minimum_1_2",
          "risk_reward":rr,"entry":entry,"stop":stop,"target":target,"score":None}
    rr_points=2 if rr>=3 else 1
    score=departure+rr_points+mtf+vp+duration_points+approach
    return {"status":"eligible" if score>=9 else "monitor" if score>=7 else "reject","score":score,
      "criteria":{"departure":departure,"risk_reward":rr_points,"multi_timeframe":mtf,"visits":vp,"duration":duration_points,"approach":approach},
      "entry":entry,"stop":stop,"target":target,"risk_reward":rr,
      "order_type":"MARKET_BUY" if direction=="DEMAND" else "MARKET_SELL","direction":"BUY" if direction=="DEMAND" else "SELL",
      "target_rule":"first_opposing_zone_proximal_edge","unknown":[]}
