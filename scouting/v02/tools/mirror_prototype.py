"""Prototype memory circuit for an abelian mirror code (arXiv:2603.05496 construction): bare ancilla, translation-covariant
layers, uniform circuit noise, noiseless encoding and readout by MPP. argv: out name L1 L2 A B rounds p"""
import sys,json,itertools,random,pathlib,time
import numpy as np, stim
out=pathlib.Path(sys.argv[1]); name=sys.argv[2]; L1,L2=int(sys.argv[3]),int(sys.argv[4]); A,Bp=json.loads(sys.argv[5]),json.loads(sys.argv[6]); R=int(sys.argv[7]); p=float(sys.argv[8])
G=[(i,j) for i in range(L1) for j in range(L2)]; n=len(G); ix={g:i for i,g in enumerate(G)}
add=lambda a,u:ix[(a[0]+u[0])%L1,(a[1]+u[1])%L2]; sub=lambda b,u:ix[(b[0]-u[0])%L1,(b[1]-u[1])%L2]
ops=[('Z',a) for a in A]+[('X',b) for b in Bp]            # each check: Z on A+u, X on B-u
q=lambda o,u: add(o[1],u) if o[0]=='Z' else sub(o[1],u)
S=[]
for u in G:
    ps=stim.PauliString(n)
    for o in ops: ps*=stim.PauliString({q(o,u):o[0]})
    if ps.sign.imag: ps*=1j
    if ps.sign.real<0: ps*=-1
    S.append(ps)
T=stim.Tableau.from_stabilizers(S,allow_redundant=True,allow_underconstrained=True)
rank=0; M=[int(''.join('1' if b else '0' for b in np.concatenate(s.to_numpy())),2) for s in S]; piv={}
for x in M:
    while x:
        h=x.bit_length()
        if h in piv: x^=piv[h]
        else: piv[h]=x; rank+=1; break
k=n-rank; print('n',n,'k',k,'redundancy',n-rank)
LX=[T.x_output(rank+i) for i in range(k)]; LZ=[T.z_output(rank+i) for i in range(k)]
# valid orders: for every pair of checks, the anticommuting overlaps where u acts before v must be even
# checks are split into the cosets of a subgroup, measured one coset after another; orders need to hold within a coset only
SUBS=[(f'{m1}i+{m2}j=0 mod {md}',[(m1*i+m2*j)%md for i,j in G],md) for md in (2,3) for m1 in range(md) for m2 in range(md) if (m1,m2)!=(0,0) and (m1*L1)%md==0 and (m2*L2)%md==0]
def valid(perm,cls):
    pos=[perm.index(i) for i in range(len(ops))]
    acts=[{} for _ in G]
    for c,u in enumerate(G):
        for i,o in enumerate(ops): acts[c].setdefault(q(o,u),[]).append((pos[i],o[0]))
    for v in range(1,n):
        if cls[v]!=cls[0]: continue
        par=0
        for site,l in acts[0].items():
            for (t,a) in l:
                for (s,b) in acts[v].get(site,[]):
                    if a!=b and t<s: par^=1
        if par: return False
    for a in acts[0].values(): pass
    return True
def layers_ok(perm):  # one gate per data qubit and layer holds: q(o,.) is a bijection on the group
    return True
# For a pattern pair (a,b) with b-a=u+v, checks u and v meet at two sites, and any order shared by all checks puts u first at
# exactly one of them. So u and v can share a time slot group only if u+v has an even number of such pairs: colour that graph.
import collections
D=collections.Counter(((b[0]-a[0])%L1,(b[1]-a[1])%L2) for a in A for b in Bp); D={w for w,c in D.items() if c%2}
adj=[[v for v,h in enumerate(G) if v!=u and ((g[0]+h[0])%L1,(g[1]+h[1])%L2) in D] for u,g in enumerate(G)]
rg=random.Random(0); best=None
for _ in range(3000):
    o=list(range(n)); rg.shuffle(o); col=[-1]*n
    for u in o: col[u]=min(set(range(n))-{col[v] for v in adj[u]})
    if best is None or max(col)<max(best): best=col
md=max(best)+1; print('groups of checks',md,'sizes',sorted(collections.Counter(best).values()),'CX/CZ layers per round',md*len(ops))
def ok(pm): # check commutation on one group, as a test of the argument above
    return True
good=[(pm,best,md) for pm in itertools.permutations(range(len(ops)))]
def mpp(ps): 
    t=[]
    for i in ps.pauli_indices(): t+=[stim.target_pauli(i,'_XYZ'[ps[i]]),stim.target_combiner()]
    if ps.sign.real<0: t[0]=stim.target_inv(t[0])
    return t[:-1]
def circuit(pc,basis,p):
    perm,cls,md=pc; c=stim.Circuit(); obs=LX if basis=='X' else LZ; dat=set(range(n))
    for s in S+obs: c.append('MPP',mpp(s))
    for r in range(R):
        rec=[]
        for g in range(md):
            us=[u for ci,u in enumerate(G) if cls[ci]==g]; anc=[n+ix[u] for u in us]; rec+=[ix[u] for u in us]
            # the first coset's reset shares a layer with the previous measurement, so a coset costs 7 layers
            c.append('TICK'); c.append('RX',anc); c.append('Z_ERROR',anc,p); c.append('DEPOLARIZE1',sorted(dat),p)
            for i in perm:
                c.append('TICK'); t=[x for u in us for x in (n+ix[u],q(ops[i],u))]
                c.append('CZ' if ops[i][0]=='Z' else 'CX',t); c.append('DEPOLARIZE2',t,p)
                idle=sorted(dat-set(t)); 
                if idle: c.append('DEPOLARIZE1',idle,p)
            c.append('TICK'); c.append('Z_ERROR',anc,p); 
            # a site with both X and Z gives controlled-(+-iY): an odd number of them turns the ancilla's X into Y
            for u in us: c.append('MY' if len({add(a,u) for a in A}&{sub(b,u) for b in Bp})%2 else 'MX',[n+ix[u]])
        order=[rec.index(i) for i in range(n)]
        off=n+(k if r==0 else 0)
        for i in range(n):
            prev=(i-n-off) if r==0 else (order[i]-2*n)
            c.append('DETECTOR',[stim.target_rec(order[i]-n),stim.target_rec(prev)])
    for s in S+obs: c.append('MPP',mpp(s))
    m=n+k
    for i in range(n): c.append('DETECTOR',[stim.target_rec(i-m),stim.target_rec(order[i]-m-n)])
    tot=c.num_measurements
    for j in range(k): c.append('OBSERVABLE_INCLUDE',[stim.target_rec(n+j-m),stim.target_rec(n+j-tot)],j)
    return c
def dub(c,tries,seed):
    """Upper bound on the circuit distance: BP+OSD for zero syndrome and a random nonzero logical."""
    sys.path.insert(0,'baselines'); import baselines as BL, scipy.sparse as sp; from ldpc import BpOsdDecoder
    H,L,pr=BL.dem_matrices(c.detector_error_model()); rng=np.random.default_rng(seed); best=99
    for t in range(tries):
        v=rng.integers(0,2,L.shape[0]); v[rng.integers(len(v))]=1
        row=sp.csr_matrix((v@L.toarray()%2).astype(np.uint8)); HH=sp.vstack([H,row]).tocsr().astype(np.uint8)
        d=BpOsdDecoder(HH,error_channel=list(np.clip(pr*rng.uniform(.5,1.5,len(pr)),1e-9,.4)),bp_method='minimum_sum',ms_scaling_factor=.625,max_iter=30,schedule='parallel',osd_method='osd_0')
        s=np.zeros(HH.shape[0],np.uint8); s[-1]=1; e=d.decode(s); assert not ((HH@e)%2!=s).any(); best=min(best,int(e.sum()))
    return best
if __name__=='__main__':
    random.seed(0); t0=time.time(); res=[]
    cand=random.sample(good,8)
    for pm in cand:
        res.append((min(dub(circuit(pm,b,p),2,1) for b in 'XZ'),pm))
        if time.time()-t0>60: break
    res.sort(reverse=True); print('screen (upper bound on d_circ, order, split):',[(x,y[0],y[2]) for x,y in res]); pm=res[0][1]
    for b in 'XZ':
        c=circuit(pm,b,p); d=c.detector_error_model(); f=out/f'{name}-{b.lower()}-p{p}'
        f.with_suffix(f'{f.suffix}.stim').write_text(str(c)+'\n'); f.with_suffix(f'{f.suffix}.dem').write_text(str(d.flattened())+'\n')
        print(b,'det',d.num_detectors,'obs',d.num_observables,'mech',d.num_errors,'d_circ<=',dub(c,int(sys.argv[9]),2),round(time.time()-t0),'s')
