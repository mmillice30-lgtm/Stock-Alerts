"""The two ratings the app uses: room to move in a day, and steadiness over a year."""
from rating_common import *
from sklearn.linear_model import LogisticRegression,LinearRegression
ln=lambda f:np.log(f.clip(lower=1e-4)); tr=TR/prev
G={'atr14':ln(tr.rolling(14).mean()),'atr5':ln(tr.rolling(5).mean()),'atr60':ln(tr.rolling(60).mean()),'tr1':ln(tr),'vol1':ln(V/V.rolling(20).mean())}
G={k:v.shift(1).where(mem).astype('float32') for k,v in G.items()}; fs=list(G)
rng=np.maximum(H/O-1,1-L/O); y=ln(rng)
def st(rows): 
    X=stack(G,y,rows); ix=C.index[rows]; m=(y.loc[ix].notna()&mem.loc[ix]).values
    X['ticker']=np.broadcast_to(C.columns.values,m.shape)[m]
    for k,v in(('up',H/O-1),('dn',1-L/O),('oc',C/O-1)): X[k]=v.loc[ix].values[m]
    return X.dropna()
Tn=st(np.arange(300,len(C),5)); yr=pd.DatetimeIndex(Tn.d).year
def show(z,nm):
    z['s']=z.groupby('d').p.rank(pct=True)*100; z['b']=pd.cut(z.s,[0,20,40,60,80,100],labels=False); g=z.groupby('b')
    ic=z.groupby('d').apply(lambda q:q.p.corr(q['rng'],method='spearman')); by=z.assign(m=z['rng']>=.02).pivot_table(index='d',columns='b',values='m')
    print(nm,'IC %.2f'%ic.mean(),'moved>=1%:',(g['rng'].apply(lambda v:(v>=.01).mean())*100).round(0).tolist(),'>=2%:',(g['rng'].apply(lambda v:(v>=.02).mean())*100).round(0).tolist(),'up>=1%',(g.up.apply(lambda v:(v>=.01).mean())*100).round(0).tolist(),'dn>=1%',(g.dn.apply(lambda v:(v>=.01).mean())*100).round(0).tolist(),'end up',(g.oc.apply(lambda v:(v>0).mean())*100).round(1).tolist(),'days top>bottom %.0f%%'%((by[4]>by[0]).mean()*100))
for lab,a,b,c in(('DAY val',2015,2016,2020),('DAY TEST',2020,2021,2026)):
    m=LinearRegression().fit(Tn[yr<=a][fs],Tn[yr<=a].y); z=Tn[(yr>=b)&(yr<=c)].copy(); z['p']=m.predict(z[fs]); z['rng']=z[['up','dn']].max(axis=1); show(z,lab)
print(dict(zip(fs,m.coef_.round(3))),m.intercept_)
A=st(np.arange(len(C)-740,len(C))); A['p']=m.predict(A[fs]); h=pd.read_parquet('data/h1.parquet'); h['ts']=h.ts.dt.tz_convert('America/New_York'); h['d']=h.ts.dt.normalize().dt.tz_localize(None)
h=h.sort_values(['ticker','ts']); g=h.groupby(['ticker','d']); h['n']=g.cumcount(); e=h[h.n==1][['ticker','d','Open']].rename(columns={'Open':'e'}); r=h[h.n>=1].groupby(['ticker','d']).agg(hi=('High','max'),lo=('Low','min'),cl=('Close','last')).reset_index().merge(e,on=['ticker','d'])
z=A.drop(columns=['up','dn','oc']).merge(r,on=['ticker','d']); z['up']=z.hi/z.e-1; z['dn']=1-z.lo/z.e; z['oc']=z.cl/z.e-1; z['rng']=z[['up','dn']].max(axis=1); show(z,'DAY from 10:30, 2024-26')
# LONG steadiness
yl=C.shift(-253)/O.shift(-1)-1; lo=C[::-1].rolling(252).min()[::-1].shift(-1)/O.shift(-1)-1
P=['mom12_1','hi52','trend200','lowvol','lowmax']; Fu=['roa','roe','margin','accruals_low','low_debt','rev_growth']
X=stack({k:R(F[k]) for k in P+Fu},yl,np.arange(300,len(C),21)); rows=np.arange(300,len(C),21); ix=C.index[rows]; X['lo']=lo.loc[ix].values[(yl.loc[ix].notna()&mem.loc[ix]).values]; X=X.dropna(); yr=pd.DatetimeIndex(X.d)
for lab,tre,b,e in(('LONG val','2015-12-31','2016','2020-12-31'),('LONG TEST','2020-12-31','2021','2026-12-31')):
    trn=X[yr<=pd.Timestamp(tre)-pd.Timedelta(days=378)]; te=X[(yr>=b)&(yr<=e)]
    for nm,f in(('lowvol only',['lowvol']),('price',P),('price+fund',P+Fu)):
        m=LogisticRegression(C=.001).fit(trn[f],trn.y>-.2); z=te.copy(); z['p']=m.decision_function(z[f]); z['b']=pd.cut(z.groupby('d').p.rank(pct=True)*100,[0,20,40,60,80,100],labels=False); g=z.groupby('b')
        z['bad']=z.y<=-.2; nm=='price' and print('W',dict(zip(f,m.coef_[0].round(3)))); dd=z.pivot_table(index='d',columns='b',values='bad'); by=z.pivot_table(index=pd.DatetimeIndex(z.d).year,columns='b',values='bad')
        print(lab,nm,'lost 20%+:',(g.bad.mean()*100).round(1).tolist(),'made money',(g.y.apply(lambda v:(v>0).mean())*100).round(1).tolist(),'avg',(g.y.mean()*100).round(1).tolist(),'median',(g.y.median()*100).round(1).tolist(),'worst dip med',(g.lo.median()*100).round(1).tolist(),'years ok',int((by[4]<by[0]).sum()),len(by))
pass
