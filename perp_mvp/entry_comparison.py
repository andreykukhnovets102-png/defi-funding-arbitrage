"""Compare entry rules using the same signal, costs and timed exit."""

import json

from .liquidity import (CASES, MVP_EXECUTION, MVP_FRICTION_BPS, SECOND_MINUTE_ENTRY,
                        VOLUME_MATCHED_ENTRY, WINDOWS, add_execution_overlay,
                        read_inputs, run, timestamp, write_csv)


def compare(data_dir, holdout_data_dir, output):
    policies = (
        ('original', MVP_EXECUTION),
        ('second_minute', SECOND_MINUTE_ENTRY),
        ('previous_minute_minimum', VOLUME_MATCHED_ENTRY),
    )
    protocol = json.loads((holdout_data_dir/'protocol.json').read_text(encoding='utf-8'))
    holdout_start = timestamp(protocol['start_utc'])
    rows = []
    for symbol in CASES:
        main_markets, main_info = read_inputs(data_dir,symbol)
        add_execution_overlay(data_dir,symbol,main_markets)
        holdout_markets, holdout_info = read_inputs(holdout_data_dir,symbol)
        holdout_end = timestamp(protocol['end_by_symbol'][symbol])
        periods = [
            (period,window,main_markets,main_info)
            for period,window in WINDOWS.items()
        ]
        periods.append((protocol['period'],(holdout_start,holdout_end),
                        holdout_markets,holdout_info))
        for period,window,markets,info in periods:
            for bps in MVP_FRICTION_BPS:
                for label,policy in policies:
                    stats,trades,_,_ = run(symbol,markets,info,period,'filtered',bps,
                                           policy=policy,window=window)
                    unwound = [trade for trade in trades if trade['status']=='unwound']
                    rows.append(dict(entry_policy=label, **stats,
                                     unwind_count=len(unwound),
                                     unwind_pnl=sum(trade['net'] for trade in unwound)))

    output.mkdir(parents=True, exist_ok=True)
    write_csv(output/'summary.csv',rows)
