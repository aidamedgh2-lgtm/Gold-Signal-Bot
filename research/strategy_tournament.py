"""Predeclared XAU/USD strategy-family tournament; OHLC-only, no live side effects."""
import argparse,csv,json,math
from datetime import datetime
from pathlib import Path
from statistics import mean,pstdev

def load(path):
    with open(path,newline="",encoding="utf-8") as f:
        b=[{"time":datetime.fromisoformat(x["time"].replace("Z","+00:00")),**{k:float(x[k]) for k in ("open","high","low","close")}} for x in csv.DictReader(f)]
    b.sort(key=lambda x:x["time"])
    if len(b)<500: raise ValueError("Need at least 500 M15 bars")
    if any(y["time"]<=x["time"] for x,y in zip(b,b[1:])): raise ValueError("Duplicate/unordered timestamps")
    return b

def ema(x,n):
    a=2/(n+1); out=[]; v=None
    for z in x: v=z if v is None else a*z+(1-a)*v; out.append(v)
    return out

def features(b):
    c=[x["close"] for x in b]; h=[x["high"] for x in b]; l=[x["low"] for x in b]
    e20,e50,e200=ema(c,20),ema(c,50),ema(c,200); tr=[]; atr=[None]*len(b); rsi=[None]*len(b)
    for i,x in enumerate(b):
        pc=c[i-1] if i else c[i]
        tr.append(max(x["high"]-x["low"],abs(x["high"]-pc),abs(x["low"]-pc)))
        if i>=13: atr[i]=sum(tr[i-13:i+1])/14
        if i>=14:
            ds=[c[j]-c[j-1] for j in range(i-13,i+1)]
            g=mean(max(d,0) for d in ds); q=mean(max(-d,0) for d in ds)
            rsi[i]=100 if q==0 else 100-100/(1+g/q)
    up=[None]*len(b); dn=[None]*len(b)
    for i in range(20,len(b)):
        z=c[i-19:i+1]; m=mean(z); s=pstdev(z); up[i]=m+2*s; dn[i]=m-2*s
    return c,h,l,e20,e50,e200,atr,rsi,up,dn

def signal(b,f,i,name):
    c,h,l,e20,e50,e200,atr,rsi,up,dn=f
    if i<210 or not atr[i] or atr[i]<=0:return None
    if name=="donchian20_trend":
        if c[i]>max(h[i-20:i]) and e50[i]>e200[i]:return (1,1.5,2.5)
        if c[i]<min(l[i-20:i]) and e50[i]<e200[i]:return (-1,1.5,2.5)
    if name=="ema_pullback":
        if c[i-1]<e20[i-1] and c[i]>e20[i] and e50[i]>e200[i]:return (1,1.5,2)
        if c[i-1]>e20[i-1] and c[i]<e20[i] and e50[i]<e200[i]:return (-1,1.5,2)
    if name=="bollinger_reversion":
        if c[i]<dn[i] and rsi[i] is not None and rsi[i]<30:return (1,1.5,1.5)
        if c[i]>up[i] and rsi[i] is not None and rsi[i]>70:return (-1,1.5,1.5)
    if name=="rsi_reversal":
        if rsi[i-1] is not None and rsi[i-1]<25 and rsi[i]>=25:return (1,1.5,1.5)
        if rsi[i-1] is not None and rsi[i-1]>75 and rsi[i]<=75:return (-1,1.5,1.5)
    if name=="donchian55_breakout":
        if c[i]>max(h[i-55:i]) and c[i]>e200[i]:return (1,2,3)
        if c[i]<min(l[i-55:i]) and c[i]<e200[i]:return (-1,2,3)
    return None

def simulate(b,f,name,start,end,cost):
    trades=[]; i=max(start,211)
    while i<end-2:
        s=signal(b,f,i,name)
        if not s:i+=1;continue
        d,sm,tm=s; en_i=i+1; en=b[en_i]["open"]; risk=f[6][i]*sm
        if risk<=2*cost or not math.isfinite(risk):i+=1;continue
        st=en-d*risk; tp=en+d*risk*tm; last=min(end-1,en_i+96); ex=b[last]["close"]; why="time"; ex_i=last
        for j in range(en_i,last+1):
            x=b[j]
            if d==1:
                if x["open"]<=st:ex=x["open"];why="stop_gap";ex_i=j;break
                if x["open"]>=tp:ex=tp;why="target_gap";ex_i=j;break
                if x["low"]<=st:ex=st;why="stop";ex_i=j;break
                if x["high"]>=tp:ex=tp;why="target";ex_i=j;break
            else:
                if x["open"]>=st:ex=x["open"];why="stop_gap";ex_i=j;break
                if x["open"]<=tp:ex=tp;why="target_gap";ex_i=j;break
                if x["high"]>=st:ex=st;why="stop";ex_i=j;break
                if x["low"]<=tp:ex=tp;why="target";ex_i=j;break
        gross=d*(ex-en)/risk; net=gross-2*cost/risk
        trades.append({"entry_time":b[en_i]["time"].isoformat(),"exit_time":b[ex_i]["time"].isoformat(),"direction":"BUY" if d==1 else "SELL","net_r":net,"exit":why})
        i=ex_i+1
    vals=[t["net_r"] for t in trades]; wins=sum(v>0 for v in vals); gp=sum(v for v in vals if v>0); gl=-sum(v for v in vals if v<0)
    eq=peak=dd=0
    for v in vals:eq+=v;peak=max(peak,eq);dd=max(dd,peak-eq)
    return {"trades":len(vals),"win_rate_pct":round(100*wins/len(vals),2) if vals else 0,"profit_factor":round(gp/gl,3) if gl else None,"expectancy_r":round(mean(vals),4) if vals else None,"net_r":round(sum(vals),3),"max_drawdown_r":round(dd,3),"trade_log":trades}

def main():
    p=argparse.ArgumentParser();p.add_argument("--m15",required=True);p.add_argument("--cost-per-side",type=float,default=.175);p.add_argument("--out",default="research-output/strategy-tournament.json");a=p.parse_args()
    if a.cost_per_side<0:raise ValueError("Negative execution cost")
    b=load(a.m15);f=features(b);n=len(b);x=int(n*.6);y=int(n*.8)
    names=["donchian20_trend","ema_pullback","bollinger_reversion","rsi_reversal","donchian55_breakout"]; results={}
    for name in names:
        dev=simulate(b,f,name,0,x,a.cost_per_side);val=simulate(b,f,name,x,y,a.cost_per_side)
        pf=dev["profit_factor"];vf=val["profit_factor"]
        gate=(dev["trades"]>=40 and dev["expectancy_r"] is not None and dev["expectancy_r"]>0 and isinstance(pf,(int,float)) and pf>=1.15 and val["trades"]>=20 and val["expectancy_r"] is not None and val["expectancy_r"]>0 and isinstance(vf,(int,float)) and vf>=1.05)
        hold=simulate(b,f,name,y,n,a.cost_per_side) if gate else None
        results[name]={"development":dev,"validation":val,"passed_pre_holdout_gate":gate,"holdout":hold}
    report={"data":"Twelve Data XAU/USD M15 OHLC, not HFM feed; no consolidated gold volume","bars":n,"first_time":b[0]["time"].isoformat(),"last_time":b[-1]["time"].isoformat(),"split_indices":{"dev_end":x,"validation_end":y,"holdout_end":n},"cost_per_side_assumption":a.cost_per_side,"cost_note":"Assumption only; not measured HFM spread, commission or slippage.","method":"Five predeclared families; completed M15 signal, next-bar-open entry; fixed ATR stop/R target; stop-first same-bar collision; 96-bar max hold; one position at a time; holdout opened only after dev+validation gates.","strategies":results}
    out=Path(a.out);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:{q:({z:v[z] for z in ("trades","win_rate_pct","profit_factor","expectancy_r","net_r","max_drawdown_r")} if isinstance(v,dict) and "trades" in v else v) for q,v in r.items()} for k,r in results.items()},indent=2))
if __name__=="__main__":main()
