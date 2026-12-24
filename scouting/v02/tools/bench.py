"""Draft laptop timing on the X-basis model: bench.py out.jsonl model-prefix name:max_shots:cpu_seconds,...
Every decoder gets the same shots, one at a time. CPU time is this process's own; wall time depends on the machine's load."""
import sys,time,json; sys.path.insert(0,'baselines')
import baselines as BL, stim, numpy as np
out,pre=sys.argv[1:3]
DEC={'bplsd0':BL.bplsd,'relay_n1':BL.relay_nconv1,'relay_n30':BL.relay(stop_nconv=30,gamma0=0.1)}
i=pre.rindex('-p'); f=f'{pre[:i]}-x{pre[i:]}'
c=stim.Circuit.from_file(f+'.stim'); d=stim.DetectorErrorModel.from_file(f+'.dem')
det,obs=c.compile_detector_sampler(seed=7_600_000_001).sample(2000,separate_observables=True,bit_packed=True)
for job in sys.argv[3].split(','):
    nm,mx,sec=job.split(':'); D=DEC[nm].compile_decoder_for_dem(dem=d); ts=[]; fail=0; w0=time.time()
    while len(ts)<int(mx) and sum(ts)<float(sec):
        n=len(ts); t0=time.process_time(); q=D.decode_shots_bit_packed(bit_packed_detection_event_data=det[n:n+1])
        ts.append(time.process_time()-t0); fail+=int((q!=obs[n:n+1]).any())
    r=dict(model=f.split('/')[-1],dec=nm,shots=len(ts),fail=fail,cpu_ms=round(1e3*np.mean(ts),1),median_ms=round(1e3*np.median(ts),1),max_ms=round(1e3*max(ts),1),wall_ms=round(1e3*(time.time()-w0)/len(ts),1))
    print(json.dumps(r),flush=True); open(out,'a').write(json.dumps(r)+'\n')
