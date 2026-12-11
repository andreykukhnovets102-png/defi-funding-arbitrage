"""Replay the frozen 5% / 24-hour MVP on Q2 2026, with optional public downloads."""
import argparse
import csv
import hashlib
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PERIOD = 'Q2_2026'
FROZEN = ROOT.parent
DAM_SETTLEMENT = '2026-04-29T09:00:00'
DAM_DELISTING_NOTICE = 'https://www.binance.com/en/support/announcement/detail/1d2b6970facd470dbba6a674e1595bd4'


def config(project):
    sys.path.insert(0, str(project))
    import research_sources as src
    from perp_mvp import liquidity as mvp

    assert mvp.MVP_EXECUTION.size_share == .05
    assert mvp.MVP_EXECUTION.minimum_hour_coverage == 0
    assert mvp.MVP_EXECUTION.convergence_bps == math.inf
    assert mvp.MVP_FRICTION_BPS == (3, 6)
    mvp.WINDOWS[PERIOD] = (src.ts('2026-04-01'), src.ts('2026-07-01'))
    return src, mvp


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True)+'\n', encoding='utf-8')


def prepare(src, mvp, project, data, output):
    from prepare_liquidity import install_tape, jobs_for, saved, tape_file

    first, last = mvp.WINDOWS[PERIOD]
    hour = mvp.H
    end_by_symbol = {symbol:src.ts(DAM_SETTLEMENT) if symbol=='DAM' else last
                     for symbol in mvp.CASES}
    warmup = first-48*hour
    meta_path = project/'data/liquidity/metadata.json'
    metadata = json.loads(meta_path.read_text(encoding='utf-8'))
    positions = [(symbol,venue) for symbol,venues in mvp.CASES.items() for venue in venues]
    data.mkdir(parents=True, exist_ok=True)

    def load(key):
        symbol,venue = key
        end = end_by_symbol[symbol]
        grid = set(range(first,end,hour))
        prices = src.bars(symbol,venue,'trade',warmup,end,venue!='gate')
        marks = src.bars(symbol,venue,'mark',first,end)
        rates = src.funding(symbol,venue,warmup,end)
        if venue=='gate':
            prices = {t:(*bar[:4],100*bar[4]) for t,bar in prices.items()}
        missing = sorted(grid-prices.keys())
        diagnostics = dict(symbol=symbol,venue=venue,expected_hours=len(grid),
                           end_exclusive_utc=mvp.iso(end),
                           trade_hours=len(grid & prices.keys()),mark_hours=len(grid & marks.keys()),
                           funding_events=len(grid & rates.keys()),missing_trade_hours=missing)
        if missing:
            if venue!='gate':
                raise ValueError(f'{key}: missing trades outside the Gate archive')
            actual_trade_hours = set()
            for month in src.months(first,end):
                actual_trade_hours.update(int(float(row[0]))//3600*hour
                                          for row in src.gate_file(symbol,'trades',month))
            disagreement = actual_trade_hours & set(missing)
            if disagreement:
                raise ValueError(f'{key}: tape has trades for {len(disagreement)} missing hours')
            diagnostics['empty_trade_hours_verified_against_tape'] = len(missing)
        prefix = data / f'{symbol}_{venue}'
        for kind,obj in [('trade',prices),('mark',marks),('funding',rates)]:
            saved(prefix.with_suffix(f'.{kind}.csv.gz'),((t,*row) for t,row in sorted(obj.items())))
        return key,mvp.Market(prices,marks,rates,sorted(rates),{}),diagnostics

    markets = {}
    checks = []
    with ThreadPoolExecutor(4) as pool:
        for key,market,report in pool.map(load,positions):
            markets[key] = (market,None)
            checks.append(report)
            print(f'{key}: {report["trade_hours"]} trade hours, {report["funding_events"]} funding events',flush=True)

    jobs = []
    for symbol,venues in mvp.CASES.items():
        pair = [markets[symbol,v][0] for v in venues]
        buffer = {int(k):v for k,v in metadata[symbol]['buffer'].items()}
        hours = set()
        for bps in mvp.MVP_FRICTION_BPS:
            for t in range(first,end_by_symbol[symbol]-(25+mvp.RESCUE_HOURS)*hour,hour):
                signal = mvp.candidate(t,pair,venues,buffer,bps)
                if signal is not None and signal[1]>0:
                    hours.update([t+hour,t+25*hour])
        for venue in venues:
            jobs.extend(jobs_for((symbol,venue),hours,100 if venue=='gate' else 1))
    print(f'Loading {len(jobs)} public tape archives for positive signals',flush=True)
    with ThreadPoolExecutor(4) as pool:
        for key,_,prints,hours in pool.map(tape_file,jobs):
            install_tape(key,prints,hours,markets)

    for symbol,venues in mvp.CASES.items():
        pair = [markets[symbol,v][0] for v in venues]
        mvp.WINDOWS[PERIOD] = (first,end_by_symbol[symbol])
        for bps in mvp.MVP_FRICTION_BPS:
            while True:
                try:
                    mvp.run(symbol,pair,metadata[symbol],PERIOD,'filtered',bps,policy=mvp.MVP_EXECUTION)
                    break
                except mvp.MissingTape as missing:
                    key = missing.key
                    day = missing.hour//(24*hour)*(24*hour)
                    hours = set(range(missing.hour,day+24*hour,hour))-markets[key][0].tape.keys()
                    job, = jobs_for(key,hours,100 if key[1]=='gate' else 1)
                    _,_,prints,hours = tape_file(job)
                    install_tape(key,prints,hours,markets)
    mvp.WINDOWS[PERIOD] = (first,last)
    for (symbol,venue),(market,_) in markets.items():
        saved(data/f'{symbol}_{venue}.tape.csv.gz',
              (row for _,rows in sorted(market.tape.items()) for row in rows))
    save_json(data/'metadata.json',metadata)
    save_json(data/'coverage.json',checks)
    save_json(data/'source_hashes.json',src.USED)
    save_json(data/'protocol.json',dict(period=PERIOD,start_utc=mvp.iso(first),end_exclusive_utc=mvp.iso(last),
        capital=mvp.CAPITAL,size_share=mvp.MVP_EXECUTION.size_share,
        hold_hours=24,filtered=True,sliced_exit=True,friction_bps=mvp.MVP_FRICTION_BPS,fees=mvp.FEES,
        end_by_symbol={symbol:mvp.iso(end) for symbol,end in end_by_symbol.items()},
        dam_halt_source=DAM_DELISTING_NOTICE,
        metadata_sha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),
        engine_sha256=hashlib.sha256((project/'perp_mvp/liquidity.py').read_bytes()).hexdigest()))


def scan_signals(mvp, symbol, pair, meta, bps, first, end):
    venues = mvp.CASES[symbol]
    buffer = {int(k):v for k,v in meta['buffer'].items()}
    scores, positives = [], []
    for t in range(first,end-(25+mvp.RESCUE_HOURS)*mvp.H,mvp.H):
        signal = mvp.candidate(t,pair,venues,buffer,bps)
        if signal is None:
            continue
        scores.append(signal[1])
        if signal[1]<=0:
            continue
        quantity, _ = mvp.order_size(t,pair,venues,(4750.,4750.),meta,bps,mvp.MVP_EXECUTION.size_share)
        notionals = [quantity*m.prices[t-mvp.H][3] for m in pair]
        positives.append(dict(symbol=symbol,bps=bps,signal=mvp.iso(t),score_bps=signal[1],
                              quantity_at_initial_cash=quantity,notional_first=notionals[0],
                              notional_second=notionals[1],minimum_first=meta['min_notional'][0],
                              minimum_second=meta['min_notional'][1]))
    return dict(symbol=symbol,bps=bps,scored_hours=len(scores),positive_hours=len(positives),
                best_net_score_bps=max(scores,default=None)),positives


def replay(mvp,data,output):
    protocol = json.loads((data/'protocol.json').read_text(encoding='utf-8'))
    engine_hash = hashlib.sha256(Path(mvp.__file__).read_bytes()).hexdigest()
    if engine_hash not in {protocol['engine_sha256'], protocol.get('replay_engine_sha256')}:
        raise ValueError('Backtest engine does not match the holdout protocol')
    summaries,ledger,orders,scan,positives = [],[],[],[],[]
    first, last = mvp.WINDOWS[PERIOD]
    for symbol in mvp.CASES:
        pair,meta = mvp.read_inputs(data,symbol)
        end = mvp.timestamp(protocol['end_by_symbol'][symbol])
        mvp.WINDOWS[PERIOD] = (first,end)
        for bps in mvp.MVP_FRICTION_BPS:
            scores, opportunities = scan_signals(mvp,symbol,pair,meta,bps,first,end)
            scan.append(scores)
            positives.extend(opportunities)
            row, trades, fills, _ = mvp.run(symbol,pair,meta,PERIOD,'filtered',bps,
                                              policy=mvp.MVP_EXECUTION)
            paired = [t for t in trades if t['status']=='completed']
            aborted = [t for t in trades if t['status']=='unwound']
            row.update(end_exclusive_utc=mvp.iso(end),full_quarter=(end==last),
                       attempts=row['signals']-row['below_minimum'],
                       partially_filled_entries=len(aborted),
                       completed_pnl=sum(t['net'] for t in paired),
                       unwind_pnl=sum(t['net'] for t in aborted),
                       funding=sum(t['funding'] for t in trades),
                       price_pnl_before_adjustment=sum(t['price_before_adjustment'] for t in trades),
                       fees=sum(t['fees'] for t in trades),execution=sum(t['execution'] for t in trades))
            if row['net'] is not None:
                assert math.isclose(row['completed_pnl']+row['unwind_pnl'],row['net'],abs_tol=1e-7)
                assert math.isclose(row['funding']+row['price_pnl_before_adjustment']-row['fees']-row['execution'],
                                    row['net'],abs_tol=1e-7)
                assert len(paired)==row['completed']
            summaries.append(row)
            ledger.extend(trades)
            orders.extend(fills)
            print(symbol,bps,row,flush=True)
    mvp.WINDOWS[PERIOD] = (first,last)
    mvp.write_csv(output/'summary.csv',summaries)
    mvp.write_csv(output/'trades.csv',ledger)
    mvp.write_csv(output/'orders.csv',orders)
    mvp.write_csv(output/'signals_scan.csv',scan)
    mvp.write_csv(output/'positive_signal_sizes.csv',positives)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mvp',type=Path,default=FROZEN)
    parser.add_argument('--data-dir',type=Path,default=ROOT/'data')
    parser.add_argument('--output',type=Path,default=ROOT/'results')
    parser.add_argument('--fetch',action='store_true')
    args = parser.parse_args()
    project = args.mvp.resolve()
    args.output.mkdir(parents=True,exist_ok=True)
    src,mvp = config(project)
    if args.fetch:
        src.CACHE=ROOT/'cache'
        prepare(src,mvp,project,args.data_dir,args.output)
    replay(mvp,args.data_dir,args.output)


if __name__=='__main__':
    main()
