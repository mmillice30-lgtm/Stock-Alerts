"""Vectorised replica of the live scorer on completed 5m bars. Entry = next bar open."""
import sys, numpy as np, pandas as pd
sys.path.insert(0,'.')
from stockalerts.technicals import ema, rsi, macd, atr
def features(d, daily):
    d=d.set_index('ts').sort_index()
    day=pd.Series(d.index.date,index=d.index)
    o=pd.DataFrame(index=d.index)
    c=d.Close; n=d.groupby(day).cumcount(); o['n']=n
    o['price']=c; o['next_open']=d.Open.shift(-1).where(day.shift(-1)==day)
    typ=(d.High+d.Low+c)/3
    cv=d.Volume.groupby(day).cumsum(); o['vwap']=(typ*d.Volume).groupby(day).cumsum()/cv.replace(0,np.nan)
    o['vwap']=o.vwap.fillna(c)
    e9,e21=ema(c,9),ema(c,21); o['eup']=e9>e21; o['ecross']=(e9>e21)&(e9.shift()<=e21.shift())
    _,_,h=macd(c); o['mrise']=(h>0)&(h>h.shift())
    o['rsi']=rsi(c); o['atr']=atr(d)
    # rel volume vs mean of prior 4 sessions at the same bar count (as live)
    piv=pd.DataFrame({'v':cv.values,'day':day.values,'n':n.values}).pivot(index='day',columns='n',values='v').ffill(axis=1)
    base=piv.shift(1).rolling(4).mean(); base14=piv.shift(1).rolling(14,min_periods=8).mean()
    ix=(piv.index.get_indexer(day.values), n.values)
    o['rvol']=cv.values/base.values[ix]; o['rvol14']=cv.values/base14.values[ix]
    hi=d.High.where(n<6).groupby(day).transform('max'); o['orhi']=(n>=6)&(c>hi)
    o['dopen']=d.Open.groupby(day).transform('first')
    dd=daily.set_index('ts').sort_index(); dc=dd.Close
    tr=atr(dd); 
    D=pd.DataFrame({'pc':dc,'sma50':dc.rolling(50).mean(),'sma200':dc.rolling(200).mean(),'datr':tr,
      'mom12_1':dc.shift(21)/dc.shift(252)-1,'mom5':dc/dc.shift(5)-1,'mom21':dc/dc.shift(21)-1,'dvol':(dc*dd.Volume).rolling(20).mean()}).shift(1)
    D.index=[x.date() for x in D.index]
    for k in D: o[k]=D[k].reindex(day.values).values
    o['day']=day.values; o['High']=d.High; o['Low']=d.Low; o['Open']=d.Open
    up=(c>o.sma50)&(o.sma50>o.sma200); dn=(c<o.sma50)&(o.sma50<o.sma200)
    ext=(c-o.vwap)/o.atr>4
    o['up']=up; o['dn']=dn; o['ext']=ext
    o['tech']=(15*(c>o.vwap)+15*o.eup+10*o.ecross+10*o.mrise+15*o.rsi.between(50,75)+15*o.orhi+10*(o.rvol>=1.5)+5*(o.rvol>=2.5)+5*up-15*dn-10*(o.rsi>80)-15*ext).clip(0,100)
    o['minute']=o.index.hour*60+o.index.minute-570+5   # minutes after open when bar completes
    return o
def simulate(o, sig, stop_mult=1.5, rr=2.0, risk=None, cost_bps=0, live_stop=True, ref=None):
    """first signal each day per ticker -> trade walk. sig: bool series. returns trades df"""
    s=sig & o.next_open.notna()
    idx=np.flatnonzero(s.values); days=o.day.values
    first=[];last=None
    for i in idx:
        if days[i]!=last: first.append(i); last=days[i]
    H,L,O,C,V,A=(o[k].values for k in('High','Low','Open','price','vwap','atr'))
    out=[]
    N=len(o)
    for i in first:
        e=O[i+1]; p=C[i]
        if risk is not None: r=risk.values[i]; stop=p-r
        else:
            r=max(A[i]*stop_mult,p*.003); stop=p-r
            if live_stop and V[i]<p and p-V[i]<r: stop=max(stop,V[i]-.25*A[i])
        tgt=p+rr*(p-stop); R=p-stop
        if not R>0: continue
        x=None;j=i+1
        while j<N and days[j]==days[i]:
            if L[j]<=stop: x=min(stop,O[j]);why='stop';break
            if H[j]>=tgt: x=max(tgt,O[j]);why='target';break
            j+=1
        if x is None: x=C[j-1];why='eod'
        ret=x/e-1-2*cost_bps/1e4
        out.append((o.index[i],days[i],i,p,R/p,ret,ret*p/R,why))
    return pd.DataFrame(out,columns=['ts','day','i','p','riskpct','ret','R','why'])
