"""Research protocol for BTC, AIO and DAM with independent venue wallets."""
import bisect
from itertools import groupby
import csv
import gzip
import json
import math
from dataclasses import dataclass, replace
from typing import Literal
from pathlib import Path
from collections import defaultdict
from .data import iso, timestamp

H = 3_600_000
MINUTE = 60_000
CAPITAL = 10_000
SLIPPAGE = (1, 3, 6, 10)
CASES = {'BTC': ('binance', 'bybit'), 'AIO': ('binance', 'bybit'), 'DAM': ('binance', 'gate')}
FEES = {'binance': .0005, 'bybit': .00055, 'gate': .00075}
PARTICIPATION = .10
SIZE_WINDOW = 24
DELAY_MS = 6_000
EXIT_MINUTES = 15
RESCUE_HOURS = 24


class MissingTape(ValueError):
    def __init__(self, symbol, venue, hour):
        self.key = (symbol, venue)
        self.hour = hour
        super().__init__(f'Missing verified tape window {symbol} {venue} {iso(hour)}')


WINDOWS = {'Q4_2025': (timestamp('2025-10-01'), timestamp('2026-01-01')),
           'Q1_2026': (timestamp('2026-01-01'), timestamp('2026-04-01'))}


@dataclass
class Market:
    prices: dict
    marks: dict
    rates: dict
    clocks: list
    tape: dict


@dataclass(frozen=True)
class ExecutionPolicy:
    size_share: float = PARTICIPATION
    minimum_hour_coverage: float = 0.
    convergence_bps: float | None = None
    entry_rule: Literal['first_minute', 'second_minute', 'previous_minute_volume'] = 'first_minute'


MVP_EXECUTION = ExecutionPolicy(.05, convergence_bps=math.inf)
SECOND_MINUTE_ENTRY = replace(MVP_EXECUTION, entry_rule='second_minute')
VOLUME_MATCHED_ENTRY = replace(MVP_EXECUTION, entry_rule='previous_minute_volume')
EARLY_EXIT_COMPARISON = ExecutionPolicy(.05, convergence_bps=20)
MVP_FRICTION_BPS = (3, 6)


def experiment_scenarios():
    """Keep the earlier trigger in the report as an A/B comparison."""
    for bps in MVP_FRICTION_BPS:
        yield 'funding', 'funding', bps, MVP_EXECUTION
        yield 'filtered', 'filtered', bps, MVP_EXECUTION
        yield 'filtered_early', 'filtered', bps, EARLY_EXIT_COMPARISON
    yield 'static', 'static', MVP_FRICTION_BPS[0], MVP_EXECUTION


def tables(path):
    with gzip.open(path, 'rt', encoding='utf-8', newline='') as stream:
        return list(csv.reader(stream))


def read_inputs(root, symbol, include_tape=True):
    metadata = json.loads((root / 'metadata.json').read_text())
    info = metadata[symbol]
    markets = []
    for venue in CASES[symbol]:
        prefix = root / f'{symbol}_{venue}'
        prices = {int(t): tuple(map(float, values)) for t, *values in tables(prefix.with_suffix('.trade.csv.gz'))}
        marks = {int(t): tuple(map(float, values)) for t, *values in tables(prefix.with_suffix('.mark.csv.gz'))}
        rates = {int(t): (float(r), float(m) if m else None)
                 for t, r, m in tables(prefix.with_suffix('.funding.csv.gz'))}
        tape = defaultdict(list)
        if include_tape and prefix.with_suffix('.tape.csv.gz').exists():
            for t, side, price, qty in tables(prefix.with_suffix('.tape.csv.gz')):
                instant = int(t)
                tape[instant // H * H].append((instant, int(side), float(price), float(qty)))
        markets.append(Market(prices, marks, rates, sorted(rates), tape))
    return markets, info


def add_execution_overlay(root, symbol, markets):
    for venue, market in zip(CASES[symbol], markets):
        file = root / f'{symbol}_{venue}.extra.csv.gz'
        if not file.exists():
            continue
        base_hours = set(market.tape)
        for t, side, price, qty in tables(file):
            instant = int(t)
            hour = instant // H * H
            if hour not in base_hours:
                market.tape[hour].append((instant, int(side), float(price), float(qty)))


def candidate(t, markets, venues, buffer, bps):
    carry = cost = mid = 0.
    for sign, market, venue in zip((-1, 1), markets, venues):
        bar = market.prices.get(t-H)
        if bar is None:
            return None
        i = bisect.bisect_left(market.clocks, t) - 1
        if i < 1:
            return None
        latest = market.clocks[i]
        cadence = latest - market.clocks[i-1]
        count = (t+25*H-latest)//cadence - (t+H-latest)//cadence
        price = bar[3]
        carry += sign * count * market.rates[latest][0] * price
        cost += 2 * price * (FEES[venue] + bps/10000)
        mid += price/2
    direction, score = max(((d, d*carry-cost-mid*buffer.get(d, 0.))
                            for d in (1, -1)), key=lambda row: row[1])
    return direction, score/mid*10_000


def round_lot(qty, step):
    return round(math.floor(qty/step+1e-9)*step, 9)


def order_size(t, markets, venues, cash, info, bps, size_share=PARTICIPATION):
    caps = []
    liquidities = []
    for market, venue, wallet in zip(markets, venues, cash):
        recent = [market.prices.get(t-k*H) for k in range(1, SIZE_WINDOW+1)]
        mean_minute = sum(bar[4] for bar in recent if bar is not None)/(60*SIZE_WINDOW)
        liquidities.append(size_share*mean_minute)
        last = market.prices[t-H][3]
        caps.append(wallet/(last*(1 + bps/10000 + 2*FEES[venue])))
    qty = round_lot(min(*caps, *liquidities, info['max']), info['step'])
    return qty, liquidities


def liquidity_coverage(t, markets, qty):
    """Smallest venue share of past hours with enough average side turnover."""
    return min(sum(
        (bar := market.prices.get(t-k*H)) is not None and
        qty <= PARTICIPATION*bar[4]/120
        for k in range(1,SIZE_WINDOW+1)
    )/SIZE_WINDOW for market in markets)


def convergence(t, markets, direction, entry_prices, bps):
    previous = [m.prices.get(t-H) for m in markets]
    if any(bar is None for bar in previous):
        return None
    a,b = (price/(1+side*bps/10000) for price,side in zip(entry_prices,(direction,-direction)))
    spread = previous[1][3]-previous[0][3]
    return 10_000*direction*((b-a)-spread)/((a+b)/2)


def slice_targets(remaining, capacities, step):
    if abs(remaining[0]-remaining[1])<step/2:
        size = min(*remaining,*capacities)
        return size,size
    # Close only the larger residual until both legs are equal again.
    return tuple(min(capacities[i],max(0.,qty-remaining[1-i]))
                 for i,qty in enumerate(remaining))


def tape_fill(prints, desired, side, start, end, step, bps):
    """Participate in trades of the same aggressor side, with cumulative lot rounding."""
    capacity = filled = value = friction = 0.
    last = None
    for t, trade_side, price, volume in prints:
        if t >= end:
            break
        if t < start or side != trade_side:
            continue
        capacity += PARTICIPATION*volume
        target = min(desired, round_lot(capacity, step))
        delta = target - filled
        if delta <= 0:
            continue
        value += delta*price*(1+side*bps/10000)
        friction += delta*price*bps/10000
        filled = target
        last = t
        if filled == desired:
            break
    return filled, value, friction, last


def matched_entry_quantity(markets, venues, sides, entry, target, step, symbol):
    """Limit both orders by the observed volume on the sides to be traded."""
    capacities = []
    for market, venue, side in zip(markets, venues, sides):
        if entry not in market.tape:
            raise MissingTape(symbol, venue, entry)
        volume, *_ = tape_fill(market.tape[entry], target, side,
                               entry+DELAY_MS, entry+MINUTE, step, 0)
        capacities.append(volume)
    return min(capacities)


def run(symbol, markets, info, period, mode, bps, rescue=True, policy=ExecutionPolicy(), *, window=None):
    from .liquidity_wallets import Parameters, TapeWallets

    venues = CASES[symbol]
    start, end = WINDOWS[period] if window is None else window
    cash = TapeWallets(params=Parameters(venues))
    reserve = CAPITAL - sum(cash)
    buffer = {int(k): v for k, v in info['buffer'].items()} if mode == 'filtered' else {}
    step = info['step']
    trades, orders, curve = [], [], [(start, CAPITAL)]
    signals = below_minimum = rejected = normal_trades = wins = rescues = 0
    liquidity_rejected = early_exits = staged_imbalances = 0
    max_staged_exposure = 0.
    unresolved = None
    t = start
    while t+25*H < end:
        if mode=='static' and t!=start:
            break
        signal = candidate(t, markets, venues, buffer, bps)
        if signal is None or (mode!='static' and signal[1] <= 0) or (rescue and t+(25+RESCUE_HOURS)*H >= end):
            t += H
            continue
        signals += 1
        direction, forecast = signal
        sides = (direction, -direction)
        quantity, liquidity = order_size(t, markets, venues, cash, info, bps, policy.size_share)
        if any(quantity*m.prices[t-H][3] < minimum or quantity <= 0
               for m, minimum in zip(markets, info['min_notional'])):
            below_minimum += 1
            t += H
            continue
        if policy.minimum_hour_coverage and liquidity_coverage(t,markets,quantity)<policy.minimum_hour_coverage:
            liquidity_rejected += 1
            t += H
            continue
        entry = t+H
        entry_minute = entry if policy.entry_rule=='first_minute' else entry+MINUTE
        entry_deadline = entry_minute+MINUTE
        if policy.entry_rule=='previous_minute_volume':
            quantity = matched_entry_quantity(markets,venues,sides,entry,quantity,step,symbol)
            if not quantity or any(quantity*m.prices[t-H][3] < minimum
                                   for m, minimum in zip(markets, info['min_notional'])):
                liquidity_rejected += 1
                t += H
                continue
        exit_ = end-(RESCUE_HOURS+1)*H if mode=='static' else t+25*H
        starting_equity = reserve + sum(cash)
        fees = friction = funding = cashflow = 0.
        position = [0., 0.]
        entry_price = [0., 0.]
        stages = []
        exit_reason = 'unwind'

        def observe(hour, include_extreme):
            nonlocal unresolved, funding
            marks = [m.marks[hour] for m in markets]
            for i,(q,market,mark) in enumerate(zip(position,markets,marks)):
                if q and hour>entry and hour in market.rates:
                    rate,price = market.rates[hour]
                    payment = -q*(price if price is not None else mark[0])*rate
                    cash.apply(i,'settle',hour,amount=payment)
                    funding += payment
                adverse = (mark[2] if q>0 else mark[1]) if include_extreme else mark[0]
                if cash[i]+q*(adverse-entry_price[i]) <= abs(q)*adverse*.005:
                    unresolved = 'maintenance margin at '+iso(hour)
            curve.append((hour,reserve+sum(c+q*(m[0]-p) for c,q,m,p in zip(cash,position,marks,entry_price))))

        def order(i, side, amount, hour, begin, deadline, stage, prints=None):
            nonlocal fees, friction, cashflow
            if not amount:
                return 0., 0., None
            market, venue = markets[i], venues[i]
            if hour not in market.tape:
                raise MissingTape(symbol, venue, hour)
            q, value, adjustment, last = tape_fill(market.tape[hour] if prints is None else prints, amount, side,
                                                    begin, deadline, step, bps)
            fee = value*FEES[venue]
            fees += fee
            friction += adjustment
            cashflow -= side*value
            if q:
                cash.apply(i,'fill',last,notional=value,fee=fee)
            orders.append(dict(symbol=symbol, period=period, mode=mode, bps=bps, signal=iso(t),
                               venue=venue, stage=stage, from_utc=iso(begin), until_utc=iso(deadline),
                               side=side, requested=amount, filled=q,
                               vwap=value/q if q else '', fee=fee, last_fill=iso(last) if last else ''))
            stages.append((stage,q))
            return q, value, last

        def staged_exit(hour):
            """Size slices on the previous minute, then replay the next one."""
            nonlocal staged_imbalances,max_staged_exposure
            lengths = [abs(q) for q in position]
            prints_by_minute = []
            for i,market in enumerate(markets):
                if hour not in market.tape:
                    raise MissingTape(symbol,venues[i],hour)
                prints_by_minute.append({minute:list(prints) for minute,prints in groupby(
                    market.tape[hour],key=lambda row:(row[0]-hour)//MINUTE)})
            for minute in range(1,60):
                if max(lengths)<step/2:
                    break
                capacities = [round_lot(PARTICIPATION*sum(row[3] for row in group.get(minute-1,())
                              if row[0]>=hour+DELAY_MS and row[1]==-sides[i]),step)
                              for i,group in enumerate(prints_by_minute)]
                targets = slice_targets(lengths,capacities,step)
                begin = hour+minute*MINUTE
                for i,amount in enumerate(targets):
                    closed,value,last = order(i,-sides[i],amount,hour,begin,begin+MINUTE,'staged_exit',
                                              prints_by_minute[i].get(minute,()))
                    if closed:
                        lengths[i] = round(lengths[i]-closed,9)
                        position[i] = lengths[i]*sides[i]
                        cash.apply(i,'settle',last,amount=sides[i]*(value-closed*entry_price[i]))
                exposure = abs(lengths[0]-lengths[1])
                if exposure>=step/2:
                    staged_imbalances += 1
                    max_staged_exposure = max(max_staged_exposure,
                                              exposure*max(m.marks[hour][0] for m in markets))

        for i,d in enumerate(sides):
            q,value,_ = order(i,d,quantity,entry,entry_minute+DELAY_MS,entry_deadline,'entry')
            position[i] = d*q
            if q:
                entry_price[i] = value/q
        completed = all(abs(q)==quantity for q in position)
        if not completed:
            rejected += 1
            for i,q in enumerate(position):
                closed,value,last = order(i,-sides[i],abs(q),entry,entry_deadline,entry+EXIT_MINUTES*MINUTE,'unwind')
                position[i] -= sides[i]*closed
                if closed:
                    cash.apply(i,'settle',last,amount=sides[i]*(value-closed*entry_price[i]))
            close_clock = entry
        elif policy.convergence_bps is not None:
            exit_reason = 'time_limit'
            close_clock = exit_
            started = False
            for hour in range(entry,exit_+RESCUE_HOURS*H,H):
                observe(hour,include_extreme=False)
                if unresolved:
                    break
                opening_positions = position.copy()
                opening_cash = tuple(cash)
                improvement = convergence(hour,markets,direction,entry_price,bps) if hour>entry else None
                if not started and (hour==exit_ or improvement is not None and improvement>=policy.convergence_bps):
                    started = True
                    if hour<exit_:
                        exit_reason = 'convergence'
                        early_exits += 1
                if started:
                    staged_exit(hour)
                    close_clock = hour
                    if all(abs(q)<step/2 for q in position):
                        break
                # For an intra-hour breach, use the beginning-of-hour size as a
                # conservative bound. A mark series only provides OHLC.
                for i,(market,q) in enumerate(zip(markets,opening_positions)):
                    mark = market.marks[hour][2 if q>0 else 1]
                    if opening_cash[i]+q*(mark-entry_price[i]) <= abs(q)*mark*.005:
                        unresolved = 'maintenance margin at '+iso(hour)
                        break
                if unresolved:
                    break
        else:
            exit_reason = 'time_limit'
            close_clock = exit_
            for hour in range(entry, exit_+H, H):
                marks = [m.marks[hour] for m in markets]
                for i, (q, market, mark) in enumerate(zip(position, markets, marks)):
                    if hour>entry and hour in market.rates:
                        rate, price = market.rates[hour]
                        payment = -q*(price if price is not None else mark[0])*rate
                        cash.apply(i,'settle',hour,amount=payment)
                        funding += payment
                    adverse = (mark[2] if q>0 else mark[1]) if hour<exit_ else mark[0]
                    if cash[i]+q*(adverse-entry_price[i]) <= abs(q)*adverse*.005:
                        unresolved = 'maintenance margin at '+iso(hour)
                level = reserve+sum(c+q*(m[0]-p) for c,q,m,p in zip(cash,position,marks,entry_price))
                curve.append((hour,level))
                if unresolved:
                    break
            if not unresolved:
                for i,q in enumerate(position):
                    closed,value,last = order(i,-sides[i],abs(q),exit_,exit_+DELAY_MS,
                                         exit_+EXIT_MINUTES*MINUTE,'exit')
                    position[i] -= sides[i]*closed
                    if closed:
                        cash.apply(i,'settle',last,amount=sides[i]*(value-closed*entry_price[i]))
        closure_hour = close_clock
        if rescue and not unresolved and (not completed or policy.convergence_bps is None) and any(abs(q)>1e-8 for q in position):
            rescues += 1
            for hour in range(close_clock,close_clock+RESCUE_HOURS*H,H):
                for i,(market,q) in enumerate(zip(markets,position)):
                    if not q:
                        continue
                    mark = market.marks[hour]
                    if hour>close_clock and hour in market.rates:
                        rate, price = market.rates[hour]
                        payment = -q*(price if price is not None else mark[0])*rate
                        cash.apply(i,'settle',hour,amount=payment)
                        funding += payment
                    adverse=mark[2] if q>0 else mark[1]
                    if cash[i]+q*(adverse-entry_price[i]) <= abs(q)*adverse*.005:
                        unresolved = 'maintenance margin during unwind at '+iso(hour)
                        break
                    begin = hour+(EXIT_MINUTES*MINUTE if hour==close_clock else DELAY_MS)
                    closed,value,last=order(i,-sides[i],abs(q),hour,begin,hour+H,'rescue')
                    position[i] -= sides[i]*closed
                    if closed:
                        cash.apply(i,'settle',last,amount=sides[i]*(value-closed*entry_price[i]))
                closure_hour = hour
                marks = [m.marks[hour][0] for m in markets]
                curve.append((hour,reserve+sum(c+q*(m-p) for c,q,m,p in zip(cash,position,marks,entry_price))))
                if unresolved or all(abs(q)<1e-8 for q in position):
                    break
        if not unresolved and any(abs(q)>1e-8 for q in position):
            unresolved = 'unclosed position at '+iso(closure_hour+H)
        if unresolved:
            break
        net = reserve+sum(cash)-starting_equity
        if not math.isclose(net,cashflow+funding-fees,abs_tol=1e-7):
            raise ValueError('Cash flows fail reconciliation')
        last_fills = [timestamp(row['last_fill']) for row in orders[-len(stages):] if row['last_fill']] if stages else []
        closed_at = max(last_fills,default=close_clock)
        curve.append((closed_at,reserve+sum(cash)))
        if any(q for _,q in stages):
            normal_trades += int(completed)
            wins += int(completed and net>0)
            trades.append(dict(symbol=symbol, period=period, mode=mode, bps=bps, signal=iso(t),
                               entry=iso(entry), exit=iso(closed_at), status='completed' if completed else 'unwound',
                               exit_reason=exit_reason,
                               planned_qty=quantity, cap_first=liquidity[0], cap_second=liquidity[1],
                               forecast_net_bps=forecast, funding=funding, price_before_adjustment=cashflow+friction,
                               fees=fees, execution=friction, net=net))
        t = closure_hour+H
    if not unresolved:
        curve.append((end,reserve+sum(cash)))
    peak = CAPITAL
    dd = 0.
    for _,balance in curve:
        peak = max(peak,balance)
        dd = min(dd,balance/peak-1)
    net = reserve+sum(cash)-CAPITAL if not unresolved else None
    stats = dict(symbol=symbol, venues=' / '.join(venues), period=period, mode=mode, bps=bps,
                signals=signals, below_minimum=below_minimum, rejected=rejected, completed=normal_trades,
                wins=wins, rescues=rescues, net=net, drawdown_pct=100*dd if not unresolved else None, unresolved=unresolved)
    if policy != ExecutionPolicy():
        stats.update(liquidity_rejected=liquidity_rejected, early_exits=early_exits,
                     staged_imbalance_minutes=staged_imbalances, max_staged_exposure_usdt=max_staged_exposure)
    return stats, trades, orders, curve


def write_csv(path, rows):
    if rows:
        with path.open('w',encoding='utf-8',newline='') as stream:
            writer = csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)


def experiment(data_dir=Path('data/liquidity'), output=Path('results/liquidity')):
    output.mkdir(parents=True,exist_ok=True)
    summaries, ledger, orders, equity = [], [], [], []
    for symbol in CASES:
        markets, info = read_inputs(data_dir,symbol)
        add_execution_overlay(data_dir,symbol,markets)
        for period in WINDOWS:
            for label, mode, bps, policy in experiment_scenarios():
                row, records, fills, curve = run(symbol,markets,info,period,mode,bps,policy=policy)
                row['mode'] = label
                summaries.append(row)
                ledger.extend({**record, 'mode': label} for record in records)
                orders.extend({**fill, 'mode': label} for fill in fills)
                if bps==MVP_FRICTION_BPS[0]:
                    equity.extend(dict(symbol=symbol,period=period,mode=label,time=iso(t),equity=v)
                                  for t,v in curve)
    write_csv(output/'summary.csv',summaries)
    write_csv(output/'trades.csv',ledger)
    write_csv(output/'orders.csv',orders)
    write_csv(output/'equity.csv',equity)
    points = json.loads((data_dir/'aave_index.json').read_text(encoding='utf-8'))
    aave = []
    for period, (first,last) in zip(WINDOWS,zip(points,points[1:])):
        ratio = last['index']/first['index']
        aave.append(dict(period=period, net_after_gas=(CAPITAL-10)*ratio-10-CAPITAL,
                         net_zero_gas=CAPITAL*(ratio-1), start_block=first['block'], end_block=last['block']))
    write_csv(output/'aave.csv',aave)
    return summaries
