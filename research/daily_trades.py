import pandas as pd,numpy as np
D=pd.read_pickle('daily.pkl'); O,H,L,C,V,mem,F=(D[k] for k in('O','H','L','C','V','mem','F')); spy=D['spy']
prev=C.shift(1); TR=np.maximum(H,prev)-np.minimum(L,prev); ATR=TR.ewm(alpha=1/14,adjust=False).mean()
s200=C.rolling(200).mean(); s50=C.rolling(50).mean(); rsi2=-F['rsi2_low']; brk=C>=H.rolling(20).max().shift(1)
relv=V/V.rolling(20).mean().shift(1); mk=spy>spy.rolling(200).mean(); mkt=pd.DataFrame(np.repeat(mk.values[:,None],C.shape[1],1),C.index,C.columns)
roe=F['roe'].rank(axis=1,pct=True); up=C>s200
S={'breakout20+vol (current idea, daily)':brk&(relv>1.5)&up&(s50>s200),
 'all uptrend stocks':up,
 'pullback rsi2<10, uptrend':up&(rsi2<10),
 'pullback rsi2<5, uptrend':up&(rsi2<5),
 'pullback rsi2<10, downtrend':(~up)&(rsi2<10),
 'pullback<10 +up +SPY>200d':up&(rsi2<10)&mkt,
 'pullback<10 +up +ROE top half':up&(rsi2<10)&(roe>.5)}
o,h,l,c,a=(x.values.astype(float) for x in(O,H,L,C,ATR)); T,N=c.shape
bench=pd.DataFrame({k:(C.shift(-k)/O.shift(-1)-1).where(mem).mean(axis=1) for k in range(1,11)}).values # peers, entry same open, exit k days later close
def sim(sig,sm,tm,mx,cost=5):
    ev=np.argwhere((sig&mem).values); out=[]; free=np.zeros(N,int)
    for i,j in ev:
        if i<free[j] or i+mx>=T or not a[i,j]>0 or not o[i+1,j]>0: continue
        e=o[i+1,j]; st=e-sm*a[i,j]; tg=e+tm*a[i,j]; x=None
        for m in range(1,mx+1):
            q=i+m
            if l[q,j]<=st: x=min(st,o[q,j]);w=0;break
            if h[q,j]>=tg: x=max(tg,o[q,j]);w=1;break
        if x is None: x=c[q,j];w=2
        free[j]=q+1; ret=x/e-1-2*cost/1e4; out.append((i,j,ret,ret-bench[i,m-1],w,m))
    return pd.DataFrame(out,columns=['i','j','ret','ex','w','m'])
per=[('2005-15','2005','2015'),('2016-20','2016','2020'),('2021-26','2021','2026')]
def rep(nm,t,ps):
    y=C.index[t.i].year; s=f'{nm:38}'
    for p,b,e in ps:
        z=t[(y>=int(b))&(y<=int(e))]; w=C.index[z.i].to_period('M'); g=z.groupby(w); n=g.size(); m=z.ex.mean(); se=(((g.ex.sum()-m*n)**2).sum())**.5/n.sum()
        s+=f"| n={len(z):5} up={np.mean(z.ret>0):.0%} net={z.ret.mean()*1e4:+4.0f}bp vsPeers={m*1e4:+4.0f}bp t={m/se:+.1f} "
    print(s)
if __name__=='__main__':
    print("net of 5bp/side; rules were chosen on the first two periods")
    for sm,tm,mx in((2,2,5),(2.5,1.5,10)):
        print('stop/target/maxdays',sm,tm,mx)
        for k,s in S.items(): rep(k,sim(s,sm,tm,mx),per)
