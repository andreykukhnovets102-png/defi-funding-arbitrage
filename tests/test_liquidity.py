import unittest

from perp_mvp.liquidity import (H, MINUTE, Market, candidate, convergence, liquidity_coverage,
                               matched_entry_quantity,
                               order_size, slice_targets, tape_fill)


class LiquidityTests(unittest.TestCase):
    def test_small_size_and_strict_filter_ignore_a_current_liquidity_spike(self):
        clock = 30*H
        most = {clock-i*H: (1,1,1,1,60_000) for i in range(1,25)}
        thin = {clock-i*H: (1,1,1,1,60_000 if i<=12 else 5) for i in range(1,25)}
        markets = [Market(bars,{},{},[],{}) for bars in (most,thin)]
        qty,_ = order_size(clock,markets,('binance','bybit'),(4750,4750),{'step':1,'max':10_000},3,.025)
        self.assertEqual(qty,12)
        thin[clock] = (1,1,1,1,10**9)
        self.assertEqual(liquidity_coverage(clock,markets,qty),.5)

    def test_partial_exit_balances_the_lagging_close_before_a_new_slice(self):
        self.assertEqual(slice_targets([1000,1000],[800,300],100),(300,300))
        self.assertEqual(slice_targets([900,1000],[800,300],100),(0.,100))
        self.assertEqual(slice_targets([1000,700],[200,300],100),(200,0.))

    def test_convergence_sign_uses_previous_closes_and_position_orientation(self):
        first = Market({0:(100,100,100,100,1),H:(50,50,50,50,1)},{},{},[],{})
        second = Market({0:(100.5,100.5,100.5,100.5,1),H:(110,110,110,110,1)},{},{},[],{})
        self.assertGreater(convergence(H,[first,second],1,[100,101],0),20)
        self.assertLess(convergence(H,[first,second],-1,[100,101],0),-20)

    def test_smaller_venue_volume_and_no_current_or_future_bar(self):
        clock = 30*H
        markets = [Market({clock-i*H: (1,1,1,1,vol) for i in range(1,25)}, {}, {}, [], {})
                   for vol in (60_000, 6_000)]
        info = {'step': 3, 'max': 10_000}
        args = (clock, markets, ('binance','bybit'), (4750,4750), info, 3)
        self.assertEqual(order_size(*args), (9, [100., 10.]))
        markets[1].prices[clock] = (1,1,1,1,10**9)
        markets[1].prices[clock+H] = (1,1,1,1,10**9)
        self.assertEqual(order_size(*args), (9, [100., 10.]))

    def test_fill_side_latency_lots_and_cost(self):
        tape = [(1,1,2,2000), (6000,-1,2,2000), (7000,1,2,40),
                (8000,1,3,61), (9000,1,9,5000)]
        qty, notional, friction, when = tape_fill(tape, 20, 1, 6000, 9000, 10, 3)
        self.assertEqual((qty,when), (10,8000))
        self.assertAlmostEqual(notional, 30.009)
        self.assertAlmostEqual(friction, .009)

    def test_entry_size_uses_the_smaller_observed_side_and_rounds_down(self):
        entry = 30*H
        tapes = [
            [(entry+6_000, 1, 2, 220)],
            [(entry+5_000, -1, 2, 5_000), (entry+6_000, 1, 2, 5_000),
             (entry+8_000, -1, 2, 165), (entry+MINUTE, -1, 2, 5_000)],
        ]
        markets = [Market({}, {}, {}, [], {entry: tape}) for tape in tapes]
        args = (markets, ('binance', 'bybit'), (1, -1), entry)
        self.assertEqual(matched_entry_quantity(*args, 20, 3, 'AIO'), 15)
        self.assertEqual(matched_entry_quantity(*args, 12, 3, 'AIO'), 12)

    def test_signal_ignores_funding_at_decision_clock(self):
        clock = 48*H
        bars = {clock-H:(1,1,1,1,60_000)}
        first = Market(bars,{}, {clock-16*H:(0,None),clock-8*H:(0,None),clock:(.1,None)},
                       [clock-16*H,clock-8*H,clock],{})
        second = Market(bars,{}, {clock-16*H:(.01,None),clock-8*H:(.01,None)},
                        [clock-16*H,clock-8*H],{})
        self.assertEqual(candidate(clock, [first,second], ('binance','bybit'),{},3)[0],1)
