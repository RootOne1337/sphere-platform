"""Paired calibration measurements on the same archived Android indices."""
from Field import *
from Field.sa_arc_fit import verify_jacobian

def summarize(tag):
    a,b=[read(CACHE/f'mobile-sweep-{tag}-{v}.json')for v in ('a','b')]
    rows=[]
    for source,new in zip(a['cases'],b['cases'],strict=True):
        if source['index']!=new['index']or source.get('origin')!=new.get('origin'):raise ValueError('Different input')
        origin=new.get('origin')
        if not origin:continue
        row=dict(index=new['index'],source=origin)
        for key,x in [('before',source),('after',new)]:
            if x.get('calibration'):
                row[key]={k:x['calibration'][k] for k in ('coverage','seconds','focal','p50px','matches')}
            else:row[key+'Error']=x['reason']
        if 'before'in row and 'after'in row:
            row.update(yawDifference=scale(np.max(np.abs(np.asarray(source['angles'])-new['angles']))*180/math.pi),
               pitchDifference=scale(abs(new['pitch']-source['pitch'])*180/math.pi))
        rows.append(row)
    paired=[r for r in rows if 'before'in r and 'after'in r]
    return dict(records=len(b['cases']),available=len(rows),sameWindows=len(paired),
                before=stats([r['before']['seconds']for r in paired]),after=stats([r['after']['seconds']for r in paired]),
                yaw=stats([r['yawDifference']for r in paired]),rows=rows)

def run():
    verify_jacobian()
    result={k:summarize(k)for k in ('opening','retro')}
    result.update(seconds=5.8,limits='Timing on the same selected 640x360 samples during a physical test. Different load and cache states. No file decode, selection or global search included. Retro chooses a window using the entire recording. Differences are between methods, without ground truth.')
    for k in ('opening','retro'):
        r=result[k]
        print(k,r['sameWindows'],r['before']['p50'],r['after']['p50'],r['yaw'])
    save('sa-arc-fit',result)
if __name__=='__main__':run()
