"""QuantPulse: public-data research and local paper simulation only."""
import argparse, csv, json, math, random, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen, Request

BASE = 'https://www.okx.com'
INST = 'NVDA-USDT-SWAP'
FEE = .0005
SLIP = .0002
TP = .005
SL = .005
HORIZON = 5
START = 50.0
MAX_NOTIONAL = 25.0
DAILY_LOSS = 1.0
MAX_TRADES = 10


def api(path, **params):
    url = BASE + '/api/v5/market/' + path + '?' + urlencode(params)
    with urlopen(Request(url, headers={'User-Agent':'QuantPulse/0.1'}), timeout=12) as response:
        obj = json.load(response)
    if obj.get('code') != '0' or not obj.get('data'):
        raise RuntimeError(f'Public API error: {obj.get("msg", "empty response")}')
    return obj['data']


def candles(raw):
    rows = {int(x[0]): dict(ts=int(x[0]), open=float(x[1]), high=float(x[2]), low=float(x[3]), close=float(x[4]), volume=float(x[5])) for x in raw if len(x)>=9 and x[8]=='1'}
    return sorted(rows.values(), key=lambda x:x['ts'])


def download(n):
    if not 1 <= n <= 100000: raise ValueError('rows must be 1..100000')
    rows = {}
    after = None
    while len(rows)<n:
        params = dict(instId=INST, bar='1m', limit=min(100,n-len(rows)+1))
        if after is not None: params['after']=after
        page = api('history-candles', **params)
        batch = candles(page)
        rows.update({x['ts']:x for x in batch})
        new_after = min(int(x[0]) for x in page)
        if after is not None and new_after >= after: break
        after = new_after
        time.sleep(.25)
    return sorted(rows.values(), key=lambda x:x['ts'])[-n:]


def write_csv(path, rows):
    path=Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=['ts','open','high','low','close','volume']); w.writeheader(); w.writerows(rows)


def load_csv(path):
    with open(path, newline='', encoding='utf-8') as f:
        rows=[dict(ts=int(r['ts']), **{k:float(r[k]) for k in ['open','high','low','close','volume']}) for r in csv.DictReader(f)]
    for i,r in enumerate(rows):
        if not all(math.isfinite(r[k]) and r[k]>0 for k in ['open','high','low','close']) or not math.isfinite(r['volume']) or r['volume']<0 or r['low']>min(r['open'],r['close']) or r['high']<max(r['open'],r['close']): raise ValueError('Invalid OHLCV')
        if i and r['ts']-rows[i-1]['ts']!=60000: raise ValueError('Missing/duplicate minute; split data into continuous sections before backtest')
    return rows


def demo(n=3000):
    rng=random.Random(42); price=155.; rows=[]; start=1767225600000
    for i in range(n):
        o=price; price=o*math.exp(rng.gauss(0,.0018)); wiggle=abs(rng.gauss(0,.0008))
        rows.append(dict(ts=start+i*60000,open=o,high=max(o,price)*(1+wiggle),low=min(o,price)*(1-wiggle),close=price,volume=rng.uniform(10,100)))
    return rows


def signal(rows):
    # Untrained momentum baseline, only fully closed candles.
    return len(rows)>=6 and rows[-1]['ts']-rows[-6]['ts']==300000 and rows[-1]['close']/rows[-6]['close']-1 >= .0015


def pnl(entry, exit, notional):
    qty=notional/entry
    fees=FEE*(notional+qty*exit)
    return qty*(exit-entry)-fees, fees


def day(ts): return datetime.fromtimestamp(ts/1000,timezone.utc).strftime('%Y-%m-%d')


def backtest(rows):
    equity=START; trades=[]; i=6; current_day=''; day_start=equity; count=0
    while i+HORIZON<=len(rows):
        d=day(rows[i]['ts'])
        if d!=current_day: current_day=d; day_start=equity; count=0
        if equity<=0 or day_start-equity>=DAILY_LOSS or count>=MAX_TRADES or not signal(rows[i-6:i]): i+=1; continue
        notional=min(MAX_NOTIONAL,equity/(1+FEE)); entry=rows[i]['open']*(1+SLIP); stop=entry*(1-SL); target=entry*(1+TP)
        for j in range(i,i+HORIZON):
            r=rows[j]
            if r['low']<=stop: exit=min(stop,r['open'])*(1-SLIP); reason='stop'; break
            if r['high']>=target: exit=target*(1-SLIP); reason='target'; break
            if j==i+HORIZON-1: exit=r['close']*(1-SLIP); reason='timeout'
        net,fees=pnl(entry,exit,notional); equity+=net; count+=1
        trades.append(dict(entry_ts=rows[i]['ts'],exit_ts=rows[j]['ts']+60000,entry=entry,exit=exit,notional=notional,net=net,fees=fees,reason=reason,equity=equity)); i=j+1
    return trades


def stats(trades, start=START):
    equity=start; peak=start; dd=0
    for t in trades:
        equity+=t['net']; peak=max(peak,equity); dd=max(dd, (peak-equity)/peak)
    return dict(trades=len(trades),net_pnl=round(equity-start,6),ending_equity=round(equity,6),fees=round(sum(t['fees'] for t in trades),6),win_rate=round(sum(t['net']>0 for t in trades)/len(trades),4) if trades else None,max_realized_drawdown_pct=round(dd*100,4))


def save_json(path, obj):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf-8'); tmp.replace(path)


def report(state, out):
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    dates=sorted({day(t['exit_ts']) for t in state['trades']}|{day(int(time.time()*1000))})
    balance=START
    for d in dates:
        group=[t for t in state['trades'] if day(t['exit_ts'])==d]; s=stats(group,balance); balance+=sum(t['net'] for t in group)
        save_json(out/f'{d}.json',dict(mode='LOCAL PAPER / NOT REAL',date_utc=d,**s))
    save_json(out/'summary.json',dict(mode='LOCAL PAPER / NOT REAL',**stats(state['trades']),open_position=state['position'],errors=state['errors']))


def paper_step(state, bars, ticker, now):
    ts=int(ticker['ts']); bid=float(ticker['bidPx']); ask=float(ticker['askPx'])
    if abs(now-ts)>30000 or not (math.isfinite(bid) and math.isfinite(ask) and 0<bid<=ask): raise ValueError('Stale or invalid quote')
    d=day(now); p=state['position']
    if p:
        # Check exits on every observed quote, even when entries are disabled.
        if bid<=p['entry']*(1-SL) or bid>=p['entry']*(1+TP) or now-p['entry_ts']>=HORIZON*60000:
            reason='stop' if bid<=p['entry']*(1-SL) else ('target' if bid>=p['entry']*(1+TP) else 'timeout')
            exit=bid*(1-SLIP); net,fees=pnl(p['entry'],exit,p['notional']); state['equity']+=net
            state['trades'].append(dict(**p,exit_ts=now,exit=exit,net=net,fees=fees,reason=reason,equity=state['equity'])); state['position']=None
        return
    if not bars or now-(bars[-1]['ts']+60000)>90000 or bars[-1]['ts']+60000>now: return
    if state['last_bar']>=bars[-1]['ts']: return
    state['last_bar']=bars[-1]['ts']
    todays=[t for t in state['trades'] if day(t['exit_ts'])==d]
    if len(todays)>=MAX_TRADES or sum(t['net'] for t in todays)<=-DAILY_LOSS or (ask-bid)/ask>.001 or state['equity']<=0 or not signal(bars): return
    notional=min(MAX_NOTIONAL,state['equity']/(1+FEE)); state['position']=dict(entry_ts=now,entry=ask*(1+SLIP),notional=notional)


def new_state(): return dict(equity=START,position=None,trades=[],last_bar=0,errors=0)


def paper(out, poll, once):
    out=Path(out); out.mkdir(parents=True,exist_ok=True); path=out/'state.json'
    state=json.loads(path.read_text()) if path.exists() else new_state()
    # One process only per output folder. No private API, no exchange orders.
    while True:
        try:
            bars=candles(api('candles',instId=INST,bar='1m',limit=20)); ticker=api('ticker',instId=INST)[0]
            paper_step(state,bars,ticker,int(time.time()*1000)); save_json(path,state); report(state,out)
        except (OSError,ValueError,RuntimeError,KeyError) as e:
            state['errors']+=1; save_json(path,state); report(state,out); print(f'No new trade on data error: {e}',flush=True)
        if once: return
        time.sleep(poll)


def main():
    a=argparse.ArgumentParser(description=__doc__); sub=a.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('demo'); s.add_argument('--output',default='data/synthetic.csv')
    s=sub.add_parser('fetch'); s.add_argument('--rows',type=int,default=10000); s.add_argument('--output',default='data/nvda.csv')
    s=sub.add_parser('backtest'); s.add_argument('--input',required=True); s.add_argument('--output',default='reports/backtest.json'); s.add_argument('--source',choices=['synthetic','exchange'],required=True)
    s=sub.add_parser('paper'); s.add_argument('--out',default='reports/paper'); s.add_argument('--poll',type=int,default=10); s.add_argument('--once',action='store_true')
    args=a.parse_args()
    if args.cmd=='demo': write_csv(args.output,demo()); print('SYNTHETIC DATA ONLY')
    elif args.cmd=='fetch':
        rows=download(args.rows); write_csv(args.output,rows); print(f'Downloaded {len(rows)} confirmed candles (requested {args.rows})')
    elif args.cmd=='backtest':
        rows=load_csv(args.input); trades=backtest(rows); result=dict(source=args.source,mode='BACKTEST / NOT REAL',rows=len(rows),**stats(trades),trade_log=trades); save_json(args.output,result); print(json.dumps({k:v for k,v in result.items() if k!='trade_log'},indent=2))
    elif args.cmd=='paper':
        if args.poll<5: a.error('poll must be >=5 seconds')
        paper(args.out,args.poll,args.once)

if __name__=='__main__': main()
