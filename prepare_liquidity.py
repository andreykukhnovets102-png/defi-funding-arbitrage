"""Fetch public archives and retain the execution windows used by the experiments."""
import csv
import gzip
import io
import json
import math
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC,datetime
from decimal import Decimal
from pathlib import Path

import research_sources as src
from perp_mvp.liquidity import (CASES, H, SLIPPAGE, WINDOWS, Market, MissingTape, candidate,
                                experiment_scenarios, run)

OUT = Path('data/liquidity')
FIT_START = src.ts('2025-09-01')
FIT_END = src.ts('2025-10-01')
END = src.ts('2026-04-01')


def saved(path, rows):
    with path.open('wb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', mtime=0, filename='') as compressed:
            with io.TextIOWrapper(compressed, encoding='utf-8', newline='') as output:
                csv.writer(output, lineterminator='\n').writerows(rows)


def specs(symbol, venue):
    if venue == 'binance':
        contracts = src.api(src.BIN+'/fapi/v1/exchangeInfo')['symbols']
        item = next(r for r in contracts if r['symbol']==symbol+'USDT')
        rules = {f['filterType']: f for f in item['filters']}
        lot = rules['MARKET_LOT_SIZE']
        return Decimal(lot['stepSize']), float(lot['maxQty']), float(rules['MIN_NOTIONAL']['notional']), 1.
    if venue == 'bybit':
        item = src.api(src.BY+'/v5/market/instruments-info',category='linear',symbol=symbol+'USDT')[0]
        lot = item['lotSizeFilter']
        return Decimal(lot['qtyStep']), float(lot['maxMktOrderQty']), float(lot['minNotionalValue']), 1.
    item = src.api(src.GATE+'/futures/usdt/contracts/'+symbol+'_USDT')
    mult = Decimal(item['quanto_multiplier'])
    return mult, float(mult*int(item['order_size_max'])), 0., float(mult)


def loads(key):
    symbol, venue = key
    contract = specs(symbol, venue)
    prices = src.bars(symbol,venue,'trade',FIT_START,END,venue!='gate')
    if venue=='gate':
        prices={t:(*bar[:4],bar[4]*contract[3]) for t,bar in prices.items()}
    marks = src.bars(symbol,venue,'mark',FIT_END,END)
    rates = src.funding(symbol,venue,FIT_END-48*H,END)
    prefix = OUT / f'{symbol}_{venue}'
    for suffix, collection in [('trade',prices),('mark',marks),('funding',rates)]:
        saved(prefix.with_suffix(f'.{suffix}.csv.gz'),((t,*row) for t,row in sorted(collection.items())))
    return key,Market(prices,marks,rates,sorted(rates),{}),contract


def calibration(markets):
    a,b = (m.prices for m in markets)
    changes = []
    for t in range(FIT_START,FIT_END-24*H,H):
        k=t+24*H
        if t in a and k in a and t in b and k in b:
            changes.append(((b[k][0]-a[k][0])-(b[t][0]-a[t][0]))/((a[t][0]+b[t][0])/2))
    if len(changes) < 680:
        raise ValueError('Insufficient calibration')
    return {d:max(0., sorted(d*v for v in changes)[math.ceil(.9*len(changes))-1]) for d in (1,-1)},len(changes)


def windows(symbol, markets):
    for start,end in WINDOWS.values():
        for t in range(start,end-25*H,H):
            # The minimum friction and unfiltered rule bound the set of entry candidates.
            signal=candidate(t,markets,CASES[symbol],{},min(SLIPPAGE))
            if signal and signal[1]>0:
                yield t+H
                yield t+25*H


def tape_file(item):
    symbol,venue,date,hours,mult=item
    linear=symbol+'USDT'
    if venue=='binance':
        url=f'https://data.binance.vision/data/futures/um/daily/aggTrades/{linear}/{linear}-aggTrades-{date}.zip'
        with zipfile.ZipFile(io.BytesIO(src.response(url))) as z:
            raw=z.read(z.namelist()[0])
        rows=csv.DictReader(io.StringIO(raw.decode()))
        prints=((int(r['transact_time']),-1 if r['is_buyer_maker'].lower()=='true' else 1,
                 r['price'],float(r['quantity'])) for r in rows)
    elif venue=='bybit':
        url=f'https://public.bybit.com/trading/{linear}/{linear}{date}.csv.gz'
        rows=csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(src.response(url)))))
        prints=((round(float(r['timestamp'])*1000),1 if r['side']=='Buy' else -1,
                 r['price'],float(r['size'])) for r in rows if r.get('RPI','0')=='0')
    else:
        url=f'https://download.gatedata.org/futures_usdt/trades/{date}/{symbol}_USDT-{date}.csv.gz'
        rows=src.gate_file(symbol,'trades',date)
        prints=((round(float(r[0])*1000),1 if float(r[3])>0 else -1,r[2],abs(float(r[3]))*mult) for r in rows)
    retained=[(t,s,float(p),q) for t,s,p,q in prints if t//H*H in hours]
    return (symbol,venue),url,retained,hours


def jobs_for(key, hours, multiplier):
    symbol, venue = key
    groups = defaultdict(set)
    for t in hours:
        label = datetime.fromtimestamp(t/1000,UTC).strftime('%Y%m' if venue=='gate' else '%Y-%m-%d')
        groups[label].add(t)
    return [(symbol,venue,date,group,multiplier) for date,group in sorted(groups.items())]


def install_tape(key, prints, hours, inputs):
    market = inputs[key][0]
    for t in hours:
        market.tape[t] = [(t,0,0,0)]
    for row in sorted(prints, key=lambda row:row[0]):
        market.tape[row[0]//H*H].append(row)


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    keys=[(sym,v) for sym,venues in CASES.items() for v in venues]
    with ThreadPoolExecutor(3) as pool:
        inputs={key:(m,sp) for key,m,sp in pool.map(loads,keys)}
    meta={}
    jobs=[]
    for sym,venues in CASES.items():
        pairs=[inputs[sym,v] for v in venues]
        m,sp=zip(*pairs)
        lots,caps,mins,multipliers=zip(*sp)
        scale=10**max(0,*[-x.as_tuple().exponent for x in lots])
        step=math.lcm(*(int(x*scale) for x in lots))/scale
        buffer,count=calibration(m)
        hours=set(windows(sym,m))
        for v,mult in zip(venues,multipliers):
            jobs.extend(jobs_for((sym,v),hours,mult))
        meta[sym]={'step':step,'max':min(caps),'min_notional':mins,'buffer':buffer,
                   'fit_count':count,'candidate_windows':len(hours)}
    manifest={}
    print('Downloading',len(jobs),'archives; windows',[(k,x['candidate_windows']) for k,x in meta.items()],flush=True)
    with ThreadPoolExecutor(4) as pool:
        for key,url,prints,hours in pool.map(tape_file,jobs):
            install_tape(key,prints,hours,inputs)
            manifest[url]=manifest.get(url,0)+len(prints)
    for sym, venues in CASES.items():
        markets=[inputs[sym,v][0] for v in venues]
        published = [(mode,bps,None) for mode in ('funding','filtered','static')
                     for bps in ((3,) if mode=='static' else SLIPPAGE)]
        published.extend((mode,bps,policy) for _,mode,bps,policy in experiment_scenarios())
        for period in WINDOWS:
            for mode,bps,policy in published:
                while True:
                    try:
                        overrides = {'policy':policy} if policy is not None else {}
                        run(sym,markets,meta[sym],period,mode,bps,**overrides)
                        break
                    except MissingTape as missing:
                        # Fetch the rest of the UTC day once when an open leg needs a continuation.
                        key=missing.key
                        hour=missing.hour
                        day=hour//(24*H)*(24*H)
                        additional=set(range(hour,day+24*H,H))-inputs[key][0].tape.keys()
                        job,=jobs_for(key,additional,inputs[key][1][3])
                        _,url,prints,hours=tape_file(job)
                        install_tape(key,prints,hours,inputs)
                        manifest[url]=manifest.get(url,0)+len(prints)
    for (sym,v),(market,_) in inputs.items():
        if market.tape:
            saved(OUT/f'{sym}_{v}.tape.csv.gz',(row for _,records in sorted(market.tape.items()) for row in records))
    (OUT/'metadata.json').write_text(json.dumps(meta,indent=2)+'\n',encoding='utf-8')
    (OUT/'tape_sources.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    (OUT/'source_hashes.json').write_text(json.dumps(src.USED,sort_keys=True,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
