"""Offline regression tests. Run from the project root; no MT5 connection."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import importlib.util

mt5 = types.ModuleType('MetaTrader5')
for name, value in dict(TIMEFRAME_M1=1,TIMEFRAME_M5=5,TIMEFRAME_M15=15,
    POSITION_TYPE_BUY=0,TRADE_RETCODE_DONE=10009,TRADE_RETCODE_DONE_PARTIAL=10010,
    DEAL_ENTRY_IN=0,DEAL_ENTRY_OUT=1,DEAL_ENTRY_INOUT=2,DEAL_ENTRY_OUT_BY=3).items():
    setattr(mt5,name,value)
mt5.last_error=lambda: ('mock',)
mt5.history_deals_get=lambda **kwargs: None
mt5.positions_get=lambda **kwargs: ()
sys.modules['MetaTrader5']=mt5
import config
import strategies
# Also permits testing a patch directory against unchanged project dependencies.
root=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('strategies.hedge_breakeven',root/'strategies/hedge_breakeven.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
H=m.HedgeBreakeven
import engine
from types import SimpleNamespace as N

def pos(ticket=3,profit=0,side=1,volume=.01):
    return N(ticket=ticket,identifier=ticket,type=side,volume=volume,
             price_open=4327 if side else 4332,profit=profit,swap=0,symbol='XAUUSDm')
def context(profit,side='BUY'):
    ps=[pos(1,-1,0 if side=='BUY' else 1),pos(2,-1,0 if side=='BUY' else 1),
        pos(3,profit,1 if side=='BUY' else 0)]
    return N(positions=ps,count=len(ps),total=-2,mid=4330,prev_mid=4329)
def deal(ticket,entry,volume=.01,profit=0,commission=0,fee=0):
    return N(ticket=ticket,entry=entry,volume=volume,profit=profit,
             swap=0,commission=commission,fee=fee)

class Tests(unittest.TestCase):
    def strategy(self,side='BUY'):
        s=H(config);s._core_dir=side;return s
    def engine(self):
        e=engine.TradingEngine.__new__(engine.TradingEngine)
        e._position_ids={3};e._deal_totals={};e._round_realized=0
        e._closing_reason=None;e._history_ready=True;e._round_start=None
        e._round_opened=1;e._round_core_dir='BUY';e._round_hedged=True
        e._last_action_price=None;e.strategy=self.strategy();e.status={'symbol':'XAUUSDm'}
        e.log=lambda x: None
        return e
    def test_arm_then_exit_both_directions(self):
        for side in ['BUY','SELL']:
            s=self.strategy(side)
            self.assertEqual(s.evaluate(context(.10,side)).kind,'hold')
            self.assertEqual(s.evaluate(context(.05,side)).ticket,3)
    def test_unarmed_loss_exit(self):
        s=self.strategy()
        self.assertEqual(s.evaluate(context(-.49)).kind,'hold')
        self.assertEqual(s.evaluate(context(-.50)).ticket,3)
    def test_close_stays_latched_after_rebound(self):
        s=self.strategy();s.evaluate(context(-.50))
        self.assertEqual(s.evaluate(context(.20)).ticket,3)
    def test_ticket_disappearance_clears_request(self):
        s=self.strategy();s.evaluate(context(-.50))
        c=context(0);c.positions.pop();c.count=2;s.evaluate(c)
        self.assertNotIn(3,s._closing)
    def test_no_restart_reconstruction(self):
        d=H(config).evaluate(context(-1))
        self.assertEqual(d.kind,'hold');self.assertIn('restart',d.note)
    def test_core_does_not_flip_on_tie(self):
        s=self.strategy('SELL');c=context(0,'SELL');c.positions.append(pos(4,0,0));c.count=4
        s.evaluate(c);self.assertEqual(s._core_dir,'SELL')
    def test_volume_cap(self):
        s=self.strategy();c=context(.2)
        c.positions.append(pos(4,.2));c.count=4;c.mid=4320;c.prev_mid=4321
        self.assertIn('volume cap',s.evaluate(c).note)
    def test_indicator_error_does_not_skip_hedge_exit(self):
        e=self.engine();c=context(-.6);ps=c.positions
        e._prev_mid=4330
        e.strategy.signal=lambda ctx: (_ for _ in ()).throw(RuntimeError('MA unavailable'))
        with patch.object(engine.mt5c,'get_tick',return_value=N(bid=4330,ask=4330.2)),patch.object(engine.mt5c,'our_positions',return_value=ps),patch.object(e,'_reconcile_deals',return_value=True),patch.object(mt5,'account_info',return_value=None,create=True),patch.object(e,'_harvest_one') as close:
            e._iterate('XAUUSDm')
            self.assertEqual(close.call_args.args[1],3)
    def test_core_target_ignores_realized_hedge_loss(self):
        for side in ['BUY', 'SELL']:
            s=self.strategy(side);c=context(0,side)
            c.positions=c.positions[:2];c.count=2
            c.positions[0].profit=1.6;c.positions[1].profit=-.6
            c.total=-6.99
            self.assertEqual(s.evaluate(c).reason,'core_target')
    def test_core_target_closes_all_with_live_hedge(self):
        s=self.strategy();c=context(-2)
        c.positions[0].profit=.6;c.positions[1].profit=.4;c.total=-1
        d=s.evaluate(c)
        self.assertEqual(d.kind,'close');self.assertEqual(d.reason,'core_target')
    def test_hedge_profit_alone_does_not_meet_target(self):
        s=self.strategy();c=context(3);c.total=1
        self.assertNotEqual(s.evaluate(c).kind,'close')
    def test_core_below_target_holds(self):
        s=self.strategy();c=context(0)
        c.positions[0].profit=.50;c.positions[1].profit=.49;c.total=.99
        self.assertEqual(s.evaluate(c).kind,'hold')
    def test_backstop_still_has_priority(self):
        s=self.strategy();c=context(-17)
        c.positions[0].profit=1;c.positions[1].profit=1;c.total=-15
        self.assertEqual(s.evaluate(c).reason,'backstop')
    def test_new_basket_resets_core(self):
        s=self.strategy();s.signal=lambda ctx:'SELL'
        c=context(0);c.positions=[];c.count=0;c.total=0
        self.assertEqual(s.evaluate(c).direction,'SELL')
        self.assertIsNone(s._core_dir)
    def test_real_deal_cash_and_no_double_count(self):
        e=self.engine()
        ds=[deal(10,0,commission=-.02),deal(11,1,profit=-.12,commission=-.02,fee=-.01)]
        with patch.object(mt5,'history_deals_get',return_value=ds):
            self.assertTrue(e._reconcile_deals([]));self.assertTrue(e._reconcile_deals([]))
        self.assertAlmostEqual(e._round_realized,-.17)
    def test_delayed_exit_history_blocks_finalization(self):
        e=self.engine()
        with patch.object(mt5,'history_deals_get',return_value=[deal(10,0)]):
            self.assertFalse(e._reconcile_deals([]))
    def test_partial_fill_matches_remaining_volume(self):
        e=self.engine();p=pos(volume=.006)
        with patch.object(mt5,'history_deals_get',return_value=[deal(10,0),deal(11,1,.004,profit=-.2)]):
            self.assertTrue(e._reconcile_deals([p]))
            self.assertFalse(e._reconcile_deals([]))
        self.assertAlmostEqual(e._round_realized,-.2)
    def test_failed_position_query_is_not_flat(self):
        with patch.object(mt5,'positions_get',return_value=None):
            with self.assertRaises(RuntimeError): engine.mt5c.our_positions('XAUUSDm')
    def test_failed_close_does_not_book_snapshot(self):
        e=self.engine();p=pos(profit=-.7)
        with patch.object(config,'DRY_RUN',False),patch.object(engine.mt5c,'close_position',return_value=N(retcode=10030)),patch.object(engine.mt5c,'our_positions',return_value=[p]),patch.object(mt5,'history_deals_get',return_value=[deal(10,0)]):
            e._harvest_one([p],3,'test')
        self.assertEqual(e._round_realized,0)
    def test_dry_run_no_cash_or_record(self):
        e=self.engine()
        with patch.object(config,'DRY_RUN',True),patch.object(engine.store,'append_trade') as save:
            e._harvest_one([pos(profit=1)],3);e._record_and_close([pos()],1,'target')
            save.assert_not_called()
        self.assertEqual(e._round_realized,0)
    def test_basket_failure_latches_and_does_not_record(self):
        e=self.engine();p=pos()
        with patch.object(config,'DRY_RUN',False),patch.object(e,'_close_all'),patch.object(engine.mt5c,'our_positions',return_value=[p]),patch.object(mt5,'history_deals_get',return_value=[deal(10,0)]),patch.object(engine.store,'append_trade') as save:
            e._record_and_close([p],1,'target');save.assert_not_called()
        self.assertEqual(e._closing_reason,'target')
    def test_basket_records_actual_cash_when_flat(self):
        e=self.engine();ds=[deal(10,0),deal(11,1,profit=-.4)]
        with patch.object(config,'DRY_RUN',False),patch.object(e,'_close_all'),patch.object(engine.mt5c,'our_positions',return_value=[]),patch.object(mt5,'history_deals_get',return_value=ds),patch.object(engine.store,'append_trade') as save,patch.object(engine.store,'load_trades',return_value=[]):
            e._record_and_close([pos(profit=1)],1,'target')
            self.assertEqual(save.call_args.args[0]['pnl'],-.4)
        self.assertIsNone(e._closing_reason)

if __name__=='__main__': unittest.main(verbosity=2)
