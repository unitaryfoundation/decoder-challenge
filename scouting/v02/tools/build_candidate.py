"""Build one candidate with suite/build.py's own functions, into the scratch folder. argv: scratch, code, p, redX, redZ, qldpc-challenge clone"""
import sys,json,pathlib,time,collections
S=pathlib.Path(sys.argv[1]); code,p,rx,rz=sys.argv[2],float(sys.argv[3]),int(sys.argv[4]),int(sys.argv[5])
sys.path.insert(0,'suite'); import build as B, stim
out=S/'built'; out.mkdir(exist_ok=True); B.TASKS=out
res={}
for b,r in (('X',rx),('Z',rz)):
    t=dict(id=f"{code}-{b.lower()}-p{p}",track="qldpc-memory",code=code,basis=b,p=p,redundancy=r)
    t0=time.time()
    try: m=B.build(sys.argv[6],tasks=[t])['tasks'][t['id']]; ok=True; err=''
    except SystemExit as e:
        ok=False; err=str(e)[:600]; m=B.build(sys.argv[6],tasks=[t],check_lint=False)['tasks'][t['id']]
    c=stim.Circuit.from_file(str(out/(t['id']+'.stim'))); d=stim.DetectorErrorModel.from_file(str(out/(t['id']+'.dem')))
    w=collections.Counter(len({x.val for x in i.targets_copy() if x.is_relative_detector_id()}) for i in d if i.type=='error')
    res[b]=dict(qubits=c.num_qubits,det=m['detectors'],obs=m['observables'],mech=m['mechanisms'],red=r,emlint_ok=ok,err=err,maxdet=max(w),frac_gt2=round(1-sum(v for k,v in w.items() if k<=2)/sum(w.values()),3),sec=round(time.time()-t0,1))
json.dump(res,open(out/f'{code}.json','w'),indent=1); print(code,json.dumps(res),flush=True)
