"""Public, cacheable historical data for the isolated funding-spread study."""
import csv
import gzip
import hashlib
import io
import json
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / 'cache'
H = 3_600_000
BIN = 'https://fapi.binance.com'
BY = 'https://api.bybit.com'
GATE = 'https://api.gateio.ws/api/v4'
USED = {}


def ts(date):
    return int(datetime.fromisoformat(date).replace(tzinfo=UTC).timestamp() * 1000)


def iso(t):
    return datetime.fromtimestamp(t / 1000, UTC).strftime('%Y-%m-%d %H:%M')


def response(url, **params):
    url = url + '?' + urlencode(params) if params else url
    CACHE.mkdir(exist_ok=True)
    key = hashlib.sha256(url.encode()).hexdigest()
    path = CACHE / key
    if not path.exists():
        for attempt in range(3):
            try:
                with urlopen(Request(url, headers={'User-Agent': 'PerpResearch/1.0'}), timeout=30) as r:
                    body = r.read()
                path.write_bytes(body)
                path.with_suffix('.url').write_text(url, encoding='utf-8')
                break
            except HTTPError as err:
                if err.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise
                time.sleep(2 ** (attempt + 1))
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
    data = path.read_bytes()
    USED[url] = hashlib.sha256(data).hexdigest()
    return data


def api(url, **params):
    obj = json.loads(response(url, **params))
    if isinstance(obj, dict) and 'retCode' in obj:
        if obj['retCode']:
            raise ValueError(obj['retMsg'])
        return obj['result']['list']
    return obj


def months(left, right):
    d = datetime.fromtimestamp(left / 1000, UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while int(d.timestamp()*1000) < right:
        yield d.strftime('%Y%m')
        d = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=UTC)


def gate_file(symbol, kind, month):
    url = f'https://download.gatedata.org/futures_usdt/{kind}/{month}/{symbol}_USDT-{month}.csv.gz'
    return csv.reader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(response(url))), encoding='utf-8'))


def candle(values):
    o,h,l,c = map(float, values)
    if not (0 < l <= min(o,c) <= max(o,c) <= h and math.isfinite(h)):
        raise ValueError('Invalid OHLC')
    return o,h,l,c


def add(table, key, value):
    if key in table:
        raise ValueError(f'Duplicate timestamp {iso(key)}')
    table[key] = value


def bars(symbol, venue, kind, left, right, require_grid=True):
    result = {}
    if venue == 'gate':
        for m in months(left, right):
            if kind == 'mark':
                prev = -1
                for raw in gate_file(symbol, 'mark_prices', m):
                    sec = float(raw[0])
                    if sec < prev:
                        raise ValueError('Non-monotone Gate marks')
                    prev = sec
                    t = int(sec) // 3600 * H
                    if left <= t < right:
                        p = float(raw[2])
                        if not math.isfinite(p) or p<=0:
                            raise ValueError('Invalid Gate mark')
                        if t in result:
                            o,h,l,_ = result[t]
                            result[t] = (o,max(h,p),min(l,p),p)
                        else:
                            result[t] = (p,p,p,p)
            else:
                for raw in gate_file(symbol, 'candlesticks_1h', m):
                    t = int(raw[0])*1000
                    if left <= t < right:
                        add(result,t,(*candle([raw[5],raw[3],raw[4],raw[2]]), float(raw[1])))
    else:
        bypath = '/v5/market/kline' if kind == 'trade' else '/v5/market/mark-price-kline'
        bnpath = '/fapi/v1/klines' if kind == 'trade' else '/fapi/v1/markPriceKlines'
        for a in range(left, right, 960*H):
            b=min(a+960*H,right)-1
            if venue=='binance':
                data=api(BIN+bnpath,symbol=symbol+'USDT',interval='1h',startTime=a,endTime=b,limit=1000)
            else:
                data=api(BY+bypath,category='linear',symbol=symbol+'USDT',interval='60',start=a,end=b,limit=1000)
            for row in data:
                t=int(row[0])
                if a<=t<=b:
                    bar = candle(row[1:5])
                    add(result,t,(*bar,float(row[5])) if kind=='trade' else bar)
    miss=set(range(left,right,H))-result.keys()
    if require_grid and (miss or len(result)!=(right-left)//H):
        raise ValueError(f'{kind} missing/off-grid hours: {len(miss)}, first {iso(min(miss)) if miss else "off-grid"}')
    return result


def funding(symbol,venue,left,right):
    result={}
    def put(t,rate,mark):
        k=round(t/H)*H
        if not left<=k<right:
            return
        if abs(t-k)>5000 or not math.isfinite(rate) or abs(rate)>.2:
            raise ValueError('Invalid rate or timestamp')
        add(result,k,(rate,mark))
    if venue=='gate':
        for m in months(left,right):
            for row in gate_file(symbol,'funding_applies',m):
                put(int(float(row[0])*1000),float(row[1]),None)
    elif venue=='binance':
        for a in range(left,right,960*H):
            b=min(right,a+960*H)-1
            data=api(BIN+'/fapi/v1/fundingRate',symbol=symbol+'USDT',startTime=a,endTime=b,limit=1000)
            for r in data:
                if r.get('rateType','Regular')=='Regular':
                    put(int(r['fundingTime']),float(r['fundingRate']),float(r['markPrice']))
    else:
        end=right-1
        while end>=left:
            data=api(BY+'/v5/market/funding/history',category='linear',symbol=symbol+'USDT',startTime=left,endTime=end,limit=200)
            for r in data:
                put(int(r['fundingRateTimestamp']),float(r['fundingRate']),None)
            if len(data)<200:
                break
            oldest=min(int(r['fundingRateTimestamp']) for r in data)
            if oldest>end:
                raise ValueError('Funding cursor stalled')
            end=oldest-1
    clocks=sorted(result)
    if len(clocks)<2 or clocks[0]-left>=8*H or right-clocks[-1]>8*H or any(b-a not in (H,2*H,4*H,8*H) for a,b in zip(clocks,clocks[1:])):
        raise ValueError('Incomplete or irregular funding history')
    return result
