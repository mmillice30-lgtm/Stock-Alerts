import pandas as pd,numpy as np
F=pd.read_pickle('F.pkl')
rows=[]
for t,o in F.items():
    if t in('SPY','QQQ'): continue
    s=o[o.minute.isin([60,120,180,240])&o.next_open.notna()].copy()
    last=o.groupby('day').price.last(); s['fwd']=last.reindex(s.day).values/s.next_open-1
    s['rs']=s.price/s.dopen-1; s['gap']=s.dopen/s.pc-1; rows.append(s)
X=pd.concat(rows); X['f']=X.fwd-X.groupby([X.day,'minute']).fwd.transform('mean'); X.to_pickle('X.pkl')
X['above_vwap']=X.price>X.vwap; X['rsi50_75']=X.rsi.between(50,75); X['rv15']=X.rvol>=1.5; X['rv25']=X.rvol>=2.5
def t(z,k):
    d=z[z[k].astype(bool)].groupby('day').f.mean()-z[~z[k].astype(bool)].groupby('day').f.mean(); return f"{d.mean()*1e4:+.1f}bp t={d.mean()/d.std()*len(d)**.5:+.2f}"
print('CURRENT COMPONENTS: return to close, with vs without, vs other stocks same minute (5m, 56 days)')
for k in['above_vwap','eup','ecross','mrise','rsi50_75','orhi','rv15','rv25','up','dn','ext']: print(f"{k:12}",t(X,k))
ic=[]
for k in['tech','rs','gap','rvol14','mom12_1','mom21','mom5']:
    c=X.groupby(['day','minute'])[[k,'f']].corr('spearman').iloc[0::2,1].groupby('day').mean(); print(f"IC {k:9} {c.mean():+.4f} t={c.mean()/c.std()*len(c)**.5:+.2f}")
