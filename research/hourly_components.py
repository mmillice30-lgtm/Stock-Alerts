import pandas as pd,numpy as np
h=pd.read_parquet('data/h1.parquet'); h['ts']=h.ts.dt.tz_convert('America/New_York'); h=h[h.ticker!='^VIX']
h['day']=h.ts.dt.normalize().dt.tz_localize(None); h=h.sort_values(['ticker','ts']); g=h.groupby(['ticker','day'])
h['n']=g.cumcount(); h['cv']=g.Volume.cumsum(); h['pv']=(h[['High','Low','Close']].mean(axis=1)*h.Volume); h['vwap']=h.groupby(['ticker','day']).pv.cumsum()/h.cv.replace(0,np.nan)
h['dopen']=g.Open.transform('first'); h['last']=g.Close.transform('last'); h['bars']=g.Close.transform('size'); h['hi0']=g.High.transform('first'); h['no']=g.Open.shift(-1)
h['rvol']=h.cv/h.groupby(['ticker','n']).cv.transform(lambda v:v.shift(1).rolling(14,min_periods=8).mean())
d=pd.read_parquet('data/d1.parquet'); d=d[d.ts>='2022-06-01'].sort_values(['ticker','ts']); q=d.groupby('ticker')
d['pc']=q.Close.shift(1); d['m12']=q.Close.shift(21)/q.Close.shift(252)-1; d['m12']=d.groupby('ticker').m12.shift(1)
d['m5']=d.pc/q.Close.shift(6)-1; d['s200']=q.Close.transform(lambda c:c.rolling(200).mean().shift(1)); d['s50']=q.Close.transform(lambda c:c.rolling(50).mean().shift(1))
tr=np.maximum(d.High,d.pc)-np.minimum(d.Low,d.pc); d['atrp']=tr.groupby(d.ticker).transform(lambda x:x.rolling(14).mean().shift(1))/d.pc
d['day']=pd.to_datetime(d.ts).dt.tz_localize(None).dt.normalize()
X=h[(h.n.isin([0,1,2,3]))&(h.bars>=6)&h.no.notna()].merge(d[['ticker','day','pc','m12','m5','s50','s200','atrp']],on=['ticker','day'])
X['fwd']=X['last']/X.no-1
sp=X[X.ticker=='SPY'].set_index(['day','n']); X['spyrs']=pd.Series(list(zip(X.day,X.n))).map((sp.Close/sp.dopen-1).to_dict()).values; X['spyv']=pd.Series(list(zip(X.day,X.n))).map((sp.Close>sp.vwap).to_dict()).values
X=X[~X.ticker.isin(['SPY','QQQ'])]
X['rs']=(X.Close/X.dopen-1-X.spyrs)/X.atrp; X['gap']=(X.dopen/X.pc-1)/X.atrp; X['brk']=(X.n>0)&(X.Close>X.hi0); X['vw']=X.Close>X.vwap; X['up']=(X.Close>X.s50)&(X.s50>X.s200)
X['f']=X.fwd-X.groupby(['day','n']).fwd.transform('mean'); X.to_pickle('H.pkl')
per={'2024-25':X.day<'2026','2026':X.day>='2026'}
for nm,m in per.items():
    Z=X[m]; print(nm,'days',Z.day.nunique(),'baseline long to close',f"{Z.fwd.mean()*1e4:+.1f}bp")
    for k in['rs','gap','rvol','m12','m5']:
        c=Z.groupby(['day','n'])[[k,'f']].corr('spearman').iloc[0::2,1].groupby('day').mean(); print(f"  IC {k:5} {c.mean():+.4f} t={c.mean()/c.std()*len(c)**.5:+.2f}")
    S={'vwap':Z.vw,'breakout':Z.brk,'brk+vwap+up':Z.brk&Z.vw&Z.up,'brk+rvol1.5':Z.brk&(Z.rvol>1.5),'brk+rvol2.5':Z.brk&(Z.rvol>2.5),'brk+rvol2.5+gap>1':Z.brk&(Z.rvol>2.5)&(Z.gap>1),'brk+rs>1':Z.brk&(Z.rs>1),'brk+spy>vwap':Z.brk&Z.spyv.astype(bool),'below vwap,rs<-1':(~Z.vw)&(Z.rs<-1),'uptrend':Z.up}
    for k,s in S.items():
        z=Z[s].drop_duplicates(['ticker','day']); a=z.groupby('day').f.mean(); b=z.groupby('day').fwd.mean(); print(f"  {k:20} n={len(z):6} vs peers {a.mean()*1e4:+5.1f}bp t={a.mean()/a.std()*len(a)**.5:+.2f} | raw {b.mean()*1e4:+5.1f}bp t={b.mean()/b.std()*len(b)**.5:+.2f}")
