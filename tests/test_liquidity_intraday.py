import unittest
from datetime import datetime, timedelta, timezone

from research.liquidity_intraday import (
    validate_bars, confirmed_pivots, detect_sweep, bullish_engulfing,
    bearish_engulfing, net_rr, simulate_trades, performance_metrics,
    chronological_split, h4_regime, completed_session_levels,
    level_is_eligible, record_sweep_once, m15_structure_shift, equal_pivot_groups,
    filter_signals_by_entry_rr,
)


def bars_from(rows, step=5):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    out = []
    for i, (o, h, l, c) in enumerate(rows):
        out.append({"time": (start+timedelta(minutes=step*i)).isoformat(),
                    "open": o, "high": h, "low": l, "close": c})
    return out


class DataValidationTests(unittest.TestCase):
    def test_rejects_naive_timestamp(self):
        with self.assertRaises(ValueError):
            validate_bars([{"time":"2025-01-01T00:00:00","open":1,"high":2,"low":0,"close":1}])

    def test_rejects_unsorted_or_duplicate_times(self):
        x = bars_from([(1,2,0,1),(1,2,0,1)])
        with self.assertRaises(ValueError):
            validate_bars([x[1], x[0]])

    def test_rejects_invalid_ohlc(self):
        x = bars_from([(1,0.5,0,1)])
        with self.assertRaises(ValueError):
            validate_bars(x)


class PivotTests(unittest.TestCase):
    def test_pivot_not_available_until_third_right_bar(self):
        rows = [(5,6,4,5),(5,7,4,6),(5,8,4,6),(5,10,4,7),
                (5,8,4,6),(5,7,4,6),(5,6,4,5)]
        pivots = confirmed_pivots(bars_from(rows), 3, 3)
        high = next(p for p in pivots if p["kind"] == "high")
        self.assertEqual(high["index"], 3)
        self.assertEqual(high["available_index"], 6)

    def test_no_pivot_before_right_confirmation(self):
        rows = [(5,6,4,5),(5,7,4,6),(5,8,4,6),(5,10,4,7),(5,8,4,6)]
        self.assertEqual(confirmed_pivots(bars_from(rows),3,3), [])


class RollingRangeTests(unittest.TestCase):
    def test_median_range_matches_for_raw_and_validated_bars(self):
        from research.liquidity_intraday import median_range
        b=bars_from([(10,12,9,11),(10,14,8,11),(10,13,9,11)])
        self.assertEqual(median_range(b,3,3),4)
        self.assertEqual(median_range(validate_bars(b),3,3),4)


class SweepTests(unittest.TestCase):
    def test_bullish_ssl_sweep_and_reclaim(self):
        level={"kind":"SSL","price":100}
        self.assertEqual(detect_sweep({"low":99.0,"close":101},level,20)["direction"],"BUY")

    def test_bearish_bsl_sweep_and_reclaim(self):
        level={"kind":"BSL","price":100}
        self.assertEqual(detect_sweep({"high":101.1,"close":99},level,20)["direction"],"SELL")

    def test_rejects_insufficient_penetration(self):
        self.assertIsNone(detect_sweep({"low":99.5,"close":101},{"kind":"SSL","price":100},20))

    def test_rejects_close_that_does_not_reclaim(self):
        self.assertIsNone(detect_sweep({"low":98,"close":99},{"kind":"SSL","price":100},20))


class SetupTimingTests(unittest.TestCase):
    def test_pending_sweep_requires_later_mss_within_four_bars(self):
        from research.liquidity_intraday import _pending_sweep_valid
        pending={"index":5,"direction":"BUY"}
        self.assertTrue(_pending_sweep_valid(pending,6,"BUY",True))
        self.assertTrue(_pending_sweep_valid(pending,9,"BUY",True))
        self.assertFalse(_pending_sweep_valid(pending,10,"BUY",True))
        self.assertFalse(_pending_sweep_valid(pending,6,"SELL",True))
        self.assertFalse(_pending_sweep_valid(pending,6,"BUY",False))

    def test_m5_confirmation_waits_for_engulfing_and_excludes_deadline_bar(self):
        from research.liquidity_intraday import _find_engulfing_index
        start=datetime(2026,1,2,tzinfo=timezone.utc)
        times=[start+timedelta(minutes=5*i) for i in range(4)]
        bars=[
            {"open":9,"close":10,"high":10.5,"low":8.5},
            {"open":10,"close":8,"high":10,"low":7},
            {"open":7.5,"close":10.5,"high":11,"low":7},
            {"open":7,"close":11,"high":11.5,"low":6.5}]
        self.assertEqual(_find_engulfing_index(bars,times,start,start+timedelta(minutes=15),"BUY"),2)
        self.assertIsNone(_find_engulfing_index(bars[:3],times[:3],start,start+timedelta(minutes=10),"BUY"))


class EntryAndRiskTests(unittest.TestCase):
    def test_bullish_engulfing_requires_upper_quartile_close(self):
        prev={"open":10,"close":8}
        self.assertTrue(bullish_engulfing(prev,{"open":7.5,"close":10.5,"low":7,"high":11}))
        self.assertFalse(bullish_engulfing(prev,{"open":7.5,"close":9,"low":7,"high":11}))

    def test_bearish_engulfing_requires_lower_quartile_close(self):
        prev={"open":8,"close":10}
        self.assertTrue(bearish_engulfing(prev,{"open":10.5,"close":7.5,"low":7,"high":11}))
        self.assertFalse(bearish_engulfing(prev,{"open":10.5,"close":9,"low":7,"high":11}))

    def test_net_rr_accounts_for_costs(self):
        self.assertAlmostEqual(net_rr(100,99,103,"BUY",0.1),2.33333,places=4)
        self.assertEqual(net_rr(100,101,103,"BUY"),0.0)
        self.assertEqual(net_rr(100,99,97,"SELL"),0.0)


class ExecutionTests(unittest.TestCase):
    def test_entry_is_next_bar_open_and_stop_wins_same_bar_tie(self):
        b=bars_from([(100,101,99,100),(100,101,99,100),(100,105,94,100)])
        signals={0:{"direction":"BUY","stop":95,"target":104}}
        trades=simulate_trades(b,signals)
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]["entry"],100)
        self.assertEqual(trades[0]["entry_time"],b[1]["time"])
        self.assertEqual(trades[0]["exit_reason"],"stop")
        self.assertEqual(trades[0]["net_r"],-1)

    def test_trade_does_not_exit_early_without_stop_target_or_cutoff(self):
        b=bars_from([(100,101,99,100),(100,101,99,100),(100,101,99,100)])
        trades=simulate_trades(b,{0:{"direction":"BUY","stop":95,"target":110}})
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]["exit_reason"],"end_of_data")
        self.assertEqual(trades[0]["exit_time"],b[2]["time"])

    def test_entry_candle_stop_and_target_are_evaluated_stop_first(self):
        b=bars_from([(100,101,99,100),(100,105,94,100)])
        trades=simulate_trades(b,{0:{"direction":"BUY","stop":95,"target":104}})
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]["exit_reason"],"stop")
        self.assertEqual(trades[0]["gross_r"],-1.0)
        self.assertEqual(trades[0]["exit_time"],b[1]["time"])

    def test_fixed_cost_sample_filters_rr_at_actual_entry_open(self):
        b=bars_from([(100,101,99,100),(102,103,101,102),(100,101,99,100)])
        signals={
            0:{"direction":"BUY","stop":99,"target":104},
            1:{"direction":"BUY","stop":99,"target":103},
        }
        eligible=filter_signals_by_entry_rr(b,signals,cost_per_side=0.0,min_net_rr=2.0)
        self.assertEqual(set(eligible),{1})

    def test_minimum_net_rr_is_checked_at_actual_next_open(self):
        b=bars_from([(100,101,99,100),(102,103,101,102)])
        signals={0:{"direction":"BUY","stop":99,"target":104}}
        trades=simulate_trades(b,signals,min_net_rr=2.0)
        self.assertEqual(trades,[])

    def test_no_reentry_at_open_of_bar_that_closed_previous_trade(self):
        b=bars_from([(100,101,99,100),(100,103,99,101),(104,106,103,105)])
        signals={0:{"direction":"BUY","stop":95,"target":104},
                 1:{"direction":"SELL","stop":110,"target":90}}
        trades=simulate_trades(b,signals)
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]["exit_reason"],"target")

    def test_daily_trade_cap_is_enforced(self):
        b=bars_from([(100,101,99,100),(100,102,99,101),(101,102,100,101),
                     (101,102,100,101),(101,102,100,101),(101,102,100,101),
                     (101,102,100,101)])
        signal1={"direction":"BUY","stop":99,"target":101}
        signal2={"direction":"BUY","stop":99,"target":102}
        trades=simulate_trades(b,{0:signal1,2:signal2,4:signal2},max_trades_per_day=2)
        self.assertEqual(len(trades),2)

    def test_end_of_day_exit(self):
        b=bars_from([(100,101,99,100),(100,101,99,100),(100,101,99,100)],step=60)
        b[2]["time"]=(datetime.fromisoformat(b[0]["time"])+timedelta(days=1)).isoformat()
        trades=simulate_trades(b,{0:{"direction":"BUY","stop":95,"target":110}})
        self.assertEqual(len(trades),1)
        self.assertEqual(trades[0]["exit_reason"],"time_exit")
        self.assertEqual(trades[0]["exit_time"],b[1]["time"])


class TargetRevalidationTests(unittest.TestCase):
    def test_target_must_still_be_eligible_at_confirmation(self):
        from research.liquidity_intraday import _select_target_level
        consumed={"kind":"BSL","price":110,"available_index":1,"expires_index":20}
        untouched={"kind":"BSL","price":115,"available_index":1,"expires_index":20}
        context={"levels_by_kind":{"BSL":[consumed,untouched],"SSL":[]},
                 "levels_available":{"BSL":[1,1],"SSL":[]},
                 "levels_expiry":{"BSL":[20,20],"SSL":[]}}
        # Confirmation close has already broken 110; only 115 remains a valid target.
        target=_select_target_level(context,"BUY",5,111,0.1,105,100,0.0,2.0)
        self.assertEqual(target,115)

    def test_no_target_when_all_opposing_levels_were_consumed(self):
        from research.liquidity_intraday import _select_target_level
        consumed={"kind":"BSL","price":110,"available_index":1,"expires_index":20}
        context={"levels_by_kind":{"BSL":[consumed],"SSL":[]},
                 "levels_available":{"BSL":[1],"SSL":[]},
                 "levels_expiry":{"BSL":[20],"SSL":[]}}
        target=_select_target_level(context,"BUY",5,111,0.1,105,100,0.0,2.0)
        self.assertIsNone(target)


class LiquidityLevelIndexTests(unittest.TestCase):
    def test_level_index_returns_only_available_unexpired_levels(self):
        from research.liquidity_intraday import _eligible_liquidity_levels
        first={"kind":"BSL","price":110,"available_index":1,"expires_index":3}
        second={"kind":"BSL","price":120,"available_index":5,"expires_index":10}
        context={"levels_by_kind":{"BSL":[first,second]},
                 "levels_available":{"BSL":[1,5]},
                 "levels_expiry":{"BSL":[3,10]}}
        self.assertEqual(_eligible_liquidity_levels(context,"BSL",2,100,0),[first])
        self.assertEqual(_eligible_liquidity_levels(context,"BSL",4,100,0),[])
        self.assertEqual(_eligible_liquidity_levels(context,"BSL",6,100,0),[second])


class LiquidityLifecycleTests(unittest.TestCase):
    def test_equal_highs_use_fixed_range_tolerance_and_separation(self):
        bars=bars_from([(10,12,9,10)]*20)
        pivots=[{"kind":"high","index":3,"available_index":6,"price":10.0},
                {"kind":"high","index":9,"available_index":12,"price":10.1}]
        groups=equal_pivot_groups(pivots,bars,"high")
        self.assertEqual(len(groups),1)
        pivots[1]["price"]=10.5
        self.assertEqual(equal_pivot_groups(pivots,bars,"high"),[])


    def test_completed_day_levels_exclude_latest_session(self):
        b=bars_from([(10,12,9,11),(11,13,10,12),(12,15,11,14)],step=1440)
        levels=completed_session_levels(b,"day")
        self.assertEqual(len(levels),4)
        self.assertEqual(levels[0]["price"],12)
        self.assertEqual(levels[1]["price"],9)
        self.assertEqual(levels[0]["available_index"],1)
        self.assertEqual(levels[0]["origin_index"],0)

    def test_level_expiry_and_invalidation(self):
        level={"kind":"BSL","price":100,"available_index":5,"expires_index":10}
        self.assertFalse(level_is_eligible(level,4))
        self.assertTrue(level_is_eligible(level,7,close=100))
        self.assertFalse(level_is_eligible(level,7,close=101,tolerance=0.1))
        self.assertFalse(level_is_eligible(level,11))

    def test_level_can_be_swept_only_once(self):
        swept=set()
        self.assertTrue(record_sweep_once("L1",swept,{"direction":"BUY"}))
        self.assertFalse(record_sweep_once("L1",swept,{"direction":"BUY"}))
        self.assertFalse(record_sweep_once("L2",swept,None))

    def test_fast_structure_shift_matches_confirmed_pivot_timing(self):
        from research.liquidity_intraday import _m15_shift_fast
        b=bars_from([(5,6,4,5),(5,7,4,6),(5,8,4,6),(5,10,4,7),
                     (5,8,4,6),(5,7,4,6),(5,9,4,8),(5,13,4,12)])
        pivots=confirmed_pivots(b,3,3)
        highs=sorted((p for p in pivots if p["kind"]=="high"),key=lambda p:p["available_index"])
        lows=sorted((p for p in pivots if p["kind"]=="low"),key=lambda p:p["available_index"])
        context={"high_pivots":highs,"low_pivots":lows,
                 "high_available":[p["available_index"] for p in highs],
                 "low_available":[p["available_index"] for p in lows]}
        self.assertFalse(_m15_shift_fast(validate_bars(b),5,"BUY",context))
        self.assertTrue(_m15_shift_fast(validate_bars(b),7,"BUY",context))

    def test_structure_shift_needs_confirmed_pivot(self):
        b=bars_from([(5,6,4,5),(5,7,4,6),(5,8,4,6),(5,10,4,7),
                     (5,8,4,6),(5,7,4,6),(5,9,4,8),(5,13,4,12)])
        pivots=confirmed_pivots(b,3,3)
        self.assertFalse(m15_structure_shift(b,5,"BUY",pivots))
        self.assertTrue(m15_structure_shift(b,7,"BUY",pivots))


class ReportingTests(unittest.TestCase):
    def test_metrics_and_chronological_split(self):
        trades=[{"net_r":1},{"net_r":-1},{"net_r":2}]
        self.assertEqual(performance_metrics(trades)["trades"],3)
        rich=[{"net_r":1,"direction":"BUY","entry_time":"2026-01-01T10:00:00Z","exit_time":"2026-01-01T10:15:00Z"},
              {"net_r":-1,"direction":"SELL","entry_time":"2026-02-01T10:00:00Z","exit_time":"2026-02-01T10:30:00Z"}]
        metrics=performance_metrics(rich)
        self.assertEqual(metrics["long"]["trades"],1)
        self.assertEqual(metrics["short"]["trades"],1)
        self.assertEqual(metrics["avg_holding_minutes"],22.5)
        self.assertEqual(set(metrics["monthly"]),{"2026-01","2026-02"})
        split=chronological_split(list(range(100)))
        self.assertEqual(split,{"development":(0,60),"validation":(60,80),"holdout":(80,100)})


class H1ZoneDetectionTests(unittest.TestCase):
    def test_zone_requires_completed_impulse_and_uses_last_opposing_candle(self):
        from research.liquidity_intraday import h1_demand_supply_zones, zone_is_active
        rows=[(100,101,99,100.5)]*35
        rows[25]=(105,110,104,105.5)
        rows[29]=(105,106,103,104)
        rows[30]=(104,113,103,112)
        h1=bars_from(rows,step=60)
        self.assertEqual(h1_demand_supply_zones(h1[:30]),[])
        zones=h1_demand_supply_zones(h1)
        self.assertEqual(len(zones),1)
        self.assertEqual((zones[0]["low"],zones[0]["high"]),(103,106))
        self.assertEqual(zones[0]["created_index"],30)
        self.assertTrue(zone_is_active(zones[0],h1,30))
        self.assertFalse(zone_is_active(zones[0],h1,31))


class ZoneValidityTests(unittest.TestCase):
    def test_zone_invalidates_only_after_close_through_distal_edge(self):
        from research.liquidity_intraday import zone_is_active
        h1=bars_from([(100,102,99,101),(100,101,97,98),(99,100,97,98)])
        zone={"direction":"bull","low":98.5,"high":101,"created_index":0,"available_index":0}
        self.assertTrue(zone_is_active(zone,h1,0))
        self.assertFalse(zone_is_active(zone,h1,1))


class TwelveDataDownloaderTests(unittest.TestCase):
    def test_open_timestamps_convert_to_closed_bar_timestamps(self):
        from research.download_twelvedata import parse_values
        now=datetime(2026,1,2,0,10,tzinfo=timezone.utc)
        values=[
            {"datetime":"2026-01-02 00:05:00","open":"2500","high":"2501","low":"2499","close":"2500.5"},
            {"datetime":"2026-01-02 00:10:00","open":"2500.5","high":"2502","low":"2500","close":"2501"}]
        bars=parse_values(values,now)
        self.assertEqual(len(bars),1)
        self.assertEqual(bars[0]["time"],"2026-01-02T00:10:00Z")


class DukascopyCliConverterTests(unittest.TestCase):
    def test_bid_ask_combination_and_spread_cost(self):
        from research.convert_dukascopy_cli import combine_bid_ask
        stamp=datetime(2026,1,2,tzinfo=timezone.utc)
        bid={stamp:{"open":2500.0,"high":2502.0,"low":2499.0,"close":2501.0}}
        ask={stamp:{"open":2500.2,"high":2502.2,"low":2499.2,"close":2501.2}}
        bars,costs=combine_bid_ask(bid,ask,0.25,0.05)
        self.assertEqual(bars[0]["open"],2500.1)
        self.assertEqual(bars[0]["time"],"2026-01-02T00:05:00Z")
        self.assertAlmostEqual(costs["recommended_cost_per_side"],0.15)

    def test_complete_m5_buckets_resample_to_m15(self):
        from research.convert_dukascopy_cli import resample
        start=datetime(2026,1,2,tzinfo=timezone.utc)
        m5=[]
        for i in range(3):
            m5.append({"time":(start+timedelta(minutes=5*(i+1))).isoformat().replace("+00:00","Z"),
                       "open":10+i,"high":12+i,"low":9+i,"close":11+i})
        out=resample(m5,15)
        self.assertEqual(len(out),1)
        self.assertEqual(out[0]["time"],"2026-01-02T00:15:00Z")
        self.assertEqual(out[0]["high"],14)


class DukascopyDecoderTests(unittest.TestCase):
    def test_decodes_compressed_bid_ask_candle_record(self):
        import lzma, struct
        from datetime import date
        from research.download_dukascopy import decode_bi5
        raw=struct.pack(">IIIIIf",60,2500000,2501000,2499000,2502000,12.5)
        decoded=decode_bi5(lzma.compress(raw),date(2026,1,2))
        bar=decoded[datetime(2026,1,2,0,1,tzinfo=timezone.utc)]
        self.assertEqual(bar["open"],2500.0)
        self.assertEqual(bar["close"],2501.0)
        self.assertEqual(bar["low"],2499.0)
        self.assertEqual(bar["high"],2502.0)
        self.assertEqual(bar["volume"],12.5)


class PipelineTests(unittest.TestCase):
    def test_coverage_audit_reports_intraday_gap(self):
        b=bars_from([(10,11,9,10),(10,11,9,10),(10,11,9,10)])
        b[2]["time"]=(datetime.fromisoformat(b[1]["time"])+timedelta(minutes=20)).isoformat()
        from research.liquidity_intraday import audit_coverage
        audit=audit_coverage(b,5)
        self.assertEqual(audit["candles"],3)
        self.assertEqual(len(audit["intraday_gaps"]),1)

    def test_coverage_audit_classifies_daily_maintenance_break_separately(self):
        from research.liquidity_intraday import audit_coverage
        b=bars_from([(10,11,9,10),(10,11,9,10)],step=5)
        b[0]["time"]="2026-01-02T21:55:00Z"
        b[1]["time"]="2026-01-02T23:00:00Z"
        audit=audit_coverage(b,5)
        self.assertEqual(audit["intraday_gaps"],[])
        self.assertEqual(len(audit["scheduled_daily_breaks"]),1)

    def test_weekend_gap_through_monday_is_classified_as_weekend(self):
        from research.liquidity_intraday import audit_coverage
        b=bars_from([(10,11,9,10),(10,11,9,10)],step=5)
        b[0]["time"]="2026-01-03T13:00:00Z"
        b[1]["time"]="2026-01-05T00:00:00Z"
        audit=audit_coverage(b,5)
        self.assertEqual(audit["intraday_gaps"],[])
        self.assertEqual(len(audit["scheduled_weekend_breaks"]),1)

    def test_short_daily_maintenance_pause_is_classified(self):
        from research.liquidity_intraday import audit_coverage
        b=bars_from([(10,11,9,10),(10,11,9,10)],step=5)
        b[0]["time"]="2026-01-03T22:50:00Z"
        b[1]["time"]="2026-01-03T23:00:00Z"
        audit=audit_coverage(b,5)
        self.assertEqual(audit["intraday_gaps"],[])
        self.assertEqual(len(audit["scheduled_daily_breaks"]),1)

    def test_normal_h1_bars_are_not_marked_as_daily_closure(self):
        from research.liquidity_intraday import audit_coverage
        b=bars_from([(10,11,9,10),(10,11,9,10)],step=60)
        b[0]["time"]="2026-01-02T21:00:00Z"
        b[1]["time"]="2026-01-02T22:00:00Z"
        audit=audit_coverage(b,60)
        self.assertEqual(audit["scheduled_daily_breaks"],[])
        self.assertEqual(audit["intraday_gaps"],[])

    def test_weekend_market_closure_is_not_reported_as_intraday_gap(self):
        from research.liquidity_intraday import audit_coverage
        b=bars_from([(10,11,9,10),(10,11,9,10)],step=5)
        b[0]["time"]="2026-01-03T13:00:00Z"
        b[1]["time"]="2026-01-04T23:00:00Z"
        audit=audit_coverage(b,5)
        self.assertEqual(audit["intraday_gaps"],[])
        self.assertEqual(len(audit["scheduled_weekend_breaks"]),1)
        self.assertEqual(audit["scheduled_weekend_breaks"][0]["duration_hours"],34.0)

    def test_ab_pipeline_returns_same_split_names_and_metrics(self):
        from research.liquidity_intraday import run_ab_backtest
        m5=bars_from([(100,101,99,100)]*120,step=5)
        m15=bars_from([(100,101,99,100)]*40,step=15)
        h1=bars_from([(100,101,99,100)]*10,step=60)
        h4=bars_from([(100,101,99,100)]*5,step=240)
        result=run_ab_backtest(m5,m15,h1,h4)
        self.assertEqual(set(result["splits"]),{"development","validation","holdout"})
        self.assertIn("A_technical_control",result["splits"]["holdout"])
        self.assertIn("B_liquidity_sweep",result["splits"]["holdout"])
        self.assertIn("2.0x",result["cost_sensitivity"])
        self.assertIn("pre-filtered once by base-cost",result["cost_sensitivity_method"])
        self.assertIn("2.0x",result["cost_aware_selection"])
        self.assertEqual(set(result["split_windows"]),{"development","validation","holdout"})
        self.assertIn(result["holdout_sample"]["A_technical_control"]["status"],("target_met","insufficient_sample"))
        self.assertIn(result["holdout_sample"]["B_liquidity_sweep"]["status"],("target_met","insufficient_sample"))
        self.assertEqual(result["settings"]["risk_model"],"R-normalized research simulation; no lot sizing or account-currency PnL")

    def test_invalid_rr_stop_is_rejected_by_simulator(self):
        b=bars_from([(100,101,99,100),(100,101,99,100)])
        trades=simulate_trades(b,{0:{"direction":"BUY","stop":101,"target":105}})
        self.assertEqual(trades,[])


class CostStressInvariantTests(unittest.TestCase):
    def test_higher_cost_cannot_improve_fixed_trade_sample(self):
        from research.liquidity_intraday import _slice_simulation
        b=validate_bars(bars_from([
            (100,101,99,100),   # signal 1
            (100,101,99,100),   # entry 1
            (97.2,98,96,97.5),  # stop gap: -2.8R gross
            (100,101,99,100),   # signal 2
            (100,103,99,102),   # entry 2 reaches target
        ]))
        signals={
            0:{"direction":"BUY","stop":99,"target":110},
            3:{"direction":"BUY","stop":99,"target":102},
        }
        low_cost=_slice_simulation(b,signals,(datetime.fromisoformat(b[0]["time"])-timedelta(microseconds=1)).isoformat(),b[-1]["time"],0.05,0.0,
                                   daily_stop_r=float("inf"))
        high_cost=_slice_simulation(b,signals,(datetime.fromisoformat(b[0]["time"])-timedelta(microseconds=1)).isoformat(),b[-1]["time"],0.20,0.0,
                                    daily_stop_r=float("inf"))
        self.assertEqual([t["entry_time"] for t in low_cost],
                         [t["entry_time"] for t in high_cost])
        self.assertEqual(len(low_cost),2)
        self.assertTrue(all(high["net_r"] <= low["net_r"]
                            for low,high in zip(low_cost,high_cost)))
        self.assertLess(sum(t["net_r"] for t in high_cost),
                        sum(t["net_r"] for t in low_cost))


if __name__ == "__main__":
    unittest.main()
