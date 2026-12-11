"""Compare predeclared execution policies on the frozen MVP study periods."""
import argparse
import json
import math
import statistics
from pathlib import Path

from perp_mvp.liquidity import (CASES, EARLY_EXIT_COMPARISON, MVP_EXECUTION, MVP_FRICTION_BPS,
                                WINDOWS, ExecutionPolicy, MissingTape, add_execution_overlay,
                                experiment_scenarios, read_inputs, run, write_csv)


POLICIES = {
    'mvp': ExecutionPolicy(),
    'size_5pct': ExecutionPolicy(.05),
    'size_5pct_timed_slices': MVP_EXECUTION,
    'size_5pct_staged': EARLY_EXIT_COMPARISON,
    'size_2_5pct': ExecutionPolicy(.025),
    'size_2_5pct_strict': ExecutionPolicy(.025,.75),
    'size_2_5pct_timed_slices': ExecutionPolicy(.025,convergence_bps=math.inf),
    'size_2_5pct_staged': ExecutionPolicy(.025,convergence_bps=20),
    'size_2_5pct_strict_staged': ExecutionPolicy(.025,.75,20),
}
FRICTION = MVP_FRICTION_BPS


def download_day(symbol, markets, missing, sources):
    from prepare_liquidity import install_tape, jobs_for, tape_file
    from perp_mvp.liquidity import H
    venue = missing.key[1]
    market = markets[CASES[symbol].index(venue)]
    day = missing.hour//(24*H)*(24*H)
    hours = set(range(day,day+24*H,H))-market.tape.keys()
    multiplier = 100 if (symbol,venue)==('DAM','gate') else 1
    job, = jobs_for(missing.key,hours,multiplier)
    key,url,prints,hours = tape_file(job)
    install_tape(key,prints,hours,{key:(market,None)})
    sources[url] = sources.get(url,0)+len(prints)


def aggregate(stats, trades):
    paired = [r for r in trades if r['status']=='completed']
    failed = [r for r in trades if r['status']=='unwound']
    stats.update(attempts=stats['signals']-stats['below_minimum']-stats.get('liquidity_rejected',0),
                 closed_pairs_net=sum(r['net'] for r in paired),
                 unwound_net=sum(r['net'] for r in failed),
                 nonzero_unwinds=len(failed),
                 median_completed_quantity=statistics.median([r['planned_qty'] for r in paired]) if paired else None)
    if stats['net'] is not None and abs(stats['net']-stats['closed_pairs_net']-stats['unwound_net'])>1e-7:
        raise ValueError('Quarterly flows do not reconcile')


def compare(root, output, fetch=False):
    sources = {}
    summaries, ledger, executions = [], [], []
    output.mkdir(exist_ok=True,parents=True)
    for symbol in CASES:
        print(f'Checking {symbol}',flush=True)
        markets, info = read_inputs(root,symbol)
        original_hours = [set(m.tape) for m in markets]
        add_execution_overlay(root,symbol,markets)
        for period in WINDOWS:
            if fetch:
                for _,mode,bps,policy in experiment_scenarios():
                    while True:
                        try:
                            run(symbol,markets,info,period,mode,bps,policy=policy)
                            break
                        except MissingTape as missing:
                            download_day(symbol,markets,missing,sources)
            for name,policy in POLICIES.items():
                for bps in FRICTION:
                    while True:
                        try:
                            stats, trades, orders, _ = run(symbol,markets,info,period,'filtered',bps,policy=policy)
                            break
                        except MissingTape as missing:
                            if not fetch:
                                raise
                            download_day(symbol,markets,missing,sources)
                    for field in ('liquidity_rejected','early_exits','staged_imbalance_minutes','max_staged_exposure_usdt'):
                        stats.setdefault(field,0)
                    aggregate(stats,trades)
                    summaries.append({'policy':name,**stats})
                    ledger.extend({'policy':name,**r} for r in trades)
                    executions.extend({'policy':name,**r} for r in orders)
        if fetch:
            from prepare_liquidity import saved
            for venue,market,original in zip(CASES[symbol],markets,original_hours):
                extra = sorted(market.tape.keys()-original)
                if extra:
                    saved(root/f'{symbol}_{venue}.extra.csv.gz',(row for t in extra for row in market.tape[t]))
    write_csv(output/'summary.csv',summaries)
    write_csv(output/'trades.csv',ledger)
    write_csv(output/'orders.csv',executions)
    if fetch:
        import research_sources as source
        manifest = output/'extra_sources.json'
        hashes = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
        hashes.update({url:source.USED[url] for url in sources})
        manifest.write_text(json.dumps(hashes,sort_keys=True,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=Path('data/liquidity'))
    parser.add_argument('--output',type=Path,default=Path('results/execution_comparison'))
    parser.add_argument('--fetch',action='store_true',help='Fetch additional public trade windows when required')
    args=parser.parse_args()
    compare(args.data_dir,args.output,args.fetch)
