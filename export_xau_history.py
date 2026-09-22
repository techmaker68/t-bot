"""Read-only MT5 history export for the XAU defence comparison.

Run on the SAME Windows computer/timezone used by the bot:
    python export_xau_history.py --date 2026-09-21

No order_send, login, config edits, or position changes. Uses the terminal's
existing session. Output is a timestamped ZIP beside this script by default.
Requires the MetaTrader5 package already used by the bot.
"""
import argparse
import csv
import gzip
import hashlib
import json
import math
import sys
import tempfile
import time
import zipfile
from datetime import date, datetime, time as day_time, timedelta, timezone
from pathlib import Path

UTC = timezone.utc
TICK_FIELDS = ['time', 'time_msc', 'bid', 'ask', 'last', 'volume', 'flags', 'volume_real']
BAR_FIELDS = ['time', 'open', 'high', 'low', 'close', 'tick_volume', 'spread', 'real_volume']
DEAL_FIELDS = ['ticket', 'order', 'time', 'time_msc', 'type', 'entry', 'magic',
               'position_id', 'reason', 'volume', 'price', 'commission', 'swap',
               'profit', 'fee', 'symbol']
SPEC_FIELDS = ['name', 'digits', 'point', 'trade_contract_size', 'trade_calc_mode',
               'trade_tick_size', 'trade_tick_value', 'trade_tick_value_profit',
               'trade_tick_value_loss', 'volume_min', 'volume_max', 'volume_step',
               'currency_base', 'currency_profit', 'currency_margin', 'spread',
               'spread_float', 'trade_stops_level', 'trade_freeze_level',
               'swap_mode', 'swap_long', 'swap_short', 'filling_mode']


def scalar(value):
    return value.item() if hasattr(value, 'item') else value


def period(day, utc_date=False):
    """Bot logs use datetime.now(): default dates therefore follow this PC.

    astimezone() on each naive boundary uses the system's local timezone rules.
    Do not assume Pakistan time or use broker chart time for the bot log.
    """
    start = datetime.combine(day, day_time.min)
    end = datetime.combine(day + timedelta(days=1), day_time.min)
    if utc_date:
        return start.replace(tzinfo=UTC), end.replace(tzinfo=UTC)
    return start.astimezone(UTC), end.astimezone(UTC)


def query(api, call, *args):
    last = None
    for attempt in range(3):
        result = call(*args)
        if result is not None:
            return result, None
        last = api.last_error()
        if attempt < 2:
            time.sleep(.5)
    return None, str(last)


def export(api, symbol, start, end, folder, basis, requested_end):
    info = api.symbol_info(symbol)
    if info is None:
        raise RuntimeError(f'Symbol {symbol!r} is unavailable. Use its exact name from Market Watch with --symbol.')
    account = api.account_info()
    if account is None:
        raise RuntimeError('No readable account session. Open MT5 and connect to the intended Exness account.')
    terminal = api.terminal_info()
    if terminal is None or not terminal.connected:
        raise RuntimeError('MT5 is not connected to the broker. Connect it before exporting.')
    manifest = {
        'purpose': 'Raw inputs for historical replay; NOT backtest results',
        'created_utc': datetime.now(UTC).isoformat(), 'symbol': symbol,
        'requested_start_utc': start.isoformat(), 'requested_end_utc': requested_end.isoformat(),
        'actual_query_end_utc': end.isoformat(), 'date_interpretation': basis,
        'timestamp_units': 'time: Unix UTC seconds; time_msc: Unix UTC milliseconds',
        'local_timezone_now': str(datetime.now().astimezone().tzinfo),
        'account_currency': account.currency,
        'account_is_demo': account.trade_mode == api.ACCOUNT_TRADE_MODE_DEMO,
        'symbol_spec_snapshot': {k: scalar(getattr(info,k,None)) for k in SPEC_FIELDS},
        'spec_note': 'Current symbol specifications; not guaranteed identical to historical specifications.',
        'warnings': [], 'tick_chunks': [], 'tick_count': 0, 'invalid_quote_count': 0,
        'out_of_order_count': 0,
        'deal_scope': 'All deals on this symbol within the export window, all magic IDs; no account login/name/password.',
        'limitations': [
            'Successful API calls do not certify complete broker tick history.',
            'Empty hours and long gaps may be market closures or unavailable history; inspect before replay.',
            'Deal rows are window-limited; positions spanning the window need additional deal history.',
            'Account-level charges without this symbol may not appear in the deal export.',
            'A new strategy will change future re-entry times; fixed-entry and whole-strategy tests are separate.',
        ],
    }
    if end < requested_end:
        manifest['warnings'].append('Requested day is not complete yet; export ends at current UTC time. Collect a later export for the full day.')
    previous = None
    max_gap = 0
    with gzip.open(folder/'ticks.csv.gz', 'wt', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(TICK_FIELDS)
        lo = start
        while lo < end:
            hi = min(lo + timedelta(hours=1), end)
            ticks, error = query(api, api.copy_ticks_range, symbol, lo, hi, api.COPY_TICKS_ALL)
            count = 0
            if error:
                manifest['warnings'].append(f'Tick request failed at {lo.isoformat()}: {error}')
            else:
                for tick in ticks:
                    row = [scalar(tick[k]) for k in TICK_FIELDS]
                    stamp = int(row[1])
                    # Half-open windows avoid duplicating ticks at chunk boundaries.
                    # Preserve legitimate multiple ticks sharing a millisecond.
                    if not int(lo.timestamp()*1000) <= stamp < int(hi.timestamp()*1000):
                        continue
                    bid, ask = float(row[2]), float(row[3])
                    if not (math.isfinite(bid) and math.isfinite(ask) and 0 < bid <= ask):
                        manifest['invalid_quote_count'] += 1
                    if previous is not None:
                        if stamp < previous:
                            manifest['out_of_order_count'] += 1
                        max_gap = max(max_gap, stamp-previous)
                    previous = stamp
                    manifest.setdefault('first_tick_msc', stamp)
                    manifest['last_tick_msc'] = stamp
                    writer.writerow(row)
                    count += 1
            manifest['tick_count'] += count
            manifest['tick_chunks'].append({'from_utc':lo.isoformat(), 'to_utc_exclusive':hi.isoformat(),
                                             'count':count, 'error':error})
            print(f'{lo:%Y-%m-%d %H:%M} UTC: {count:,} ticks' + (' [API ERROR]' if error else ''), flush=True)
            lo = hi
    manifest['largest_intertick_gap_seconds'] = max_gap / 1000
    if not manifest['tick_count']:
        manifest['warnings'].append('NO TICKS: this export cannot support a tick backtest.')
    manifest['empty_tick_chunks'] = sum(c['count']==0 for c in manifest['tick_chunks'])
    if manifest['empty_tick_chunks']:
        manifest['warnings'].append('One or more hourly tick chunks are empty; inspect coverage before replay.')
    if manifest['invalid_quote_count'] or manifest['out_of_order_count']:
        manifest['warnings'].append('Invalid or out-of-order ticks found; retained for inspection, not silently corrected.')

    warm_start = start - timedelta(days=7)
    bars, error = query(api, api.copy_rates_range, symbol, api.TIMEFRAME_M5, warm_start, end)
    manifest['m5_warmup_start_utc'] = warm_start.isoformat()
    manifest['m5_count'] = 0
    manifest['m5_pre_start_count'] = 0
    with (folder/'m5_bars.csv').open('w',newline='',encoding='utf-8') as f:
        writer=csv.writer(f);writer.writerow(BAR_FIELDS)
        if bars is not None:
            for bar in bars:
                if int(bar['time']) < end.timestamp():
                    writer.writerow([scalar(bar[k]) for k in BAR_FIELDS])
                    manifest['m5_count'] += 1
                    manifest['m5_pre_start_count'] += int(int(bar['time']) < start.timestamp())
    if error or manifest['m5_pre_start_count'] < 53:
        manifest['warnings'].append(f'M5 warm-up may be insufficient: {manifest["m5_pre_start_count"]} earlier bars; API error={error}.')

    deals, error = query(api, api.history_deals_get, start, end)
    manifest['deal_count'] = 0
    with (folder/'deals.csv').open('w',newline='',encoding='utf-8') as f:
        writer=csv.writer(f);writer.writerow(DEAL_FIELDS)
        if deals is not None:
            for deal in deals:
                if deal.symbol == symbol and start.timestamp() <= deal.time < end.timestamp():
                    writer.writerow([scalar(getattr(deal,k,'')) for k in DEAL_FIELDS])
                    manifest['deal_count'] += 1
    if error:
        manifest['warnings'].append(f'Deal history query failed: {error}')
    if not manifest['deal_count']:
        manifest['warnings'].append('No matching deals: historical basket alignment/commission reconciliation needs review.')
    manifest['files_sha256'] = {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in sorted(folder.iterdir()) if p.is_file()}
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    return manifest


def main():
    parser=argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--date', default='2026-09-21', type=date.fromisoformat, help='Day in this computer timezone, as used by bot logs')
    parser.add_argument('--utc-date', action='store_true', help='Interpret --date in UTC instead of this computer timezone')
    parser.add_argument('--symbol', default='XAUUSDm', help='Exact broker symbol; no automatic substitution')
    parser.add_argument('--terminal', help='Optional exact path to terminal64.exe if multiple MT5 terminals are installed')
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent)
    args=parser.parse_args()
    start, requested_end = period(args.date, args.utc_date)
    end=min(requested_end,datetime.now(UTC))
    if start >= end:
        parser.error('The requested date is entirely in the future.')
    try:
        import MetaTrader5 as mt5
    except ImportError:
        print('MetaTrader5 is missing from this Python environment. Run this script with the Python environment used by your bot.',file=sys.stderr)
        return 1
    print('Read-only export. No orders will be sent. No bot files will be changed.')
    print(f'Query window: {start.isoformat()} to {end.isoformat()}')
    print('Use the same PC timezone as the historical bot run for date alignment.')
    try:
        initialized=mt5.initialize(args.terminal) if args.terminal else mt5.initialize()
        if not initialized:
            raise RuntimeError(f'Cannot connect to MT5: {mt5.last_error()}')
        args.output.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')
        zip_path=args.output/f'XAU-History-{args.date}-{stamp}.zip'
        with tempfile.TemporaryDirectory(prefix='xau-history-') as temp:
            folder=Path(temp)
            manifest=export(mt5,args.symbol,start,end,folder,
                            'UTC calendar date' if args.utc_date else 'Computer local calendar date (same clock as bot logs)',requested_end)
            with zipfile.ZipFile(zip_path,'w',zipfile.ZIP_DEFLATED) as archive:
                for p in sorted(folder.iterdir()):
                    archive.write(p,p.name)
        print(f'\nSaved: {zip_path.resolve()}')
        print(f'Ticks: {manifest["tick_count"]:,}; M5 bars: {manifest["m5_count"]:,}; deals: {manifest["deal_count"]:,}')
        for warning in manifest['warnings']:
            print('NOTE:',warning)
        print('Upload this ZIP for the historical defence comparison. This script does not itself run a backtest.')
        return 0 if manifest['tick_count'] else 2
    except Exception as exc:
        print(f'Export failed: {exc}',file=sys.stderr)
        return 1
    finally:
        mt5.shutdown()  # Disconnects this script's API session; does not close the terminal.


if __name__=='__main__':
    sys.exit(main())
