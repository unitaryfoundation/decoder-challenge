import stim
def conj(c,H,bias=None):
    out=stim.Circuit()
    for i in c.flattened():
        t=[x.value for x in i.targets_copy()] if i.name not in('DETECTOR','OBSERVABLE_INCLUDE','SHIFT_COORDS','TICK','QUBIT_COORDS') else None
        if i.name=='CX':
            for a,b in zip(t[::2],t[1::2]):
                g={(0,0):'CX',(0,1):'CZ',(1,0):'XCX',(1,1):'XCZ'}[(a in H,b in H)]; out.append(g,[a,b])
        elif i.name in('R','M','H','X_ERROR','Z_ERROR','RX','MX'):
            for q in t:
                sw={'R':'RX','M':'MX','X_ERROR':'Z_ERROR','Z_ERROR':'X_ERROR','RX':'R','MX':'M','H':'H'}
                out.append(sw[i.name] if q in H else i.name,[q],i.gate_args_copy())
        else: out.append(i)
    return out
def biased(c,eta):
    out=stim.Circuit()
    for i in c.flattened():
        if i.name=='DEPOLARIZE1':
            p=i.gate_args_copy()[0]; z=p*eta/(1+eta); o=(p-z)/2; out.append('PAULI_CHANNEL_1',i.targets_copy(),[o,o,z])
        else: out.append(i)
    return out
def same(a,b):
    f=lambda d:{(tuple(sorted(str(t) for t in i.targets_copy()))):i.args_copy()[0] for i in d.flattened() if i.type=='error'}
    a,b=f(a),f(b); return set(a)==set(b), max((abs(a[k]-b[k]) for k in a if k in b),default=None)
for b in 'xz':
    c=stim.Circuit.generated('surface_code:rotated_memory_'+b,distance=5,rounds=5,after_clifford_depolarization=.002,before_round_data_depolarization=.002,before_measure_flip_probability=.002,after_reset_flip_probability=.002)
    co=c.get_final_qubit_coordinates(); data={q for q,(x,y) in co.items() if x%2==1 and y%2==1}
    H={q for q in data if (co[q][0]+co[q][1])%4==0}
    x=conj(c,H); srt=lambda d: sorted(str(i) for i in d.flattened() if i.type=='error')
    D=lambda q:q.detector_error_model()
    print(b,'non-CSS version valid; uniform noise: models equal',same(D(c),D(x)),D(x).num_errors,'| Z-biased 100x: equal',same(D(biased(c,100)),D(biased(x,100))))
