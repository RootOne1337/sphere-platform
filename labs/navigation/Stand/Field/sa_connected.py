"""Only compute requests from an independent list of parking and pavement locations.
Report the denominator and each rejection. No vehicle physics results in this report.
"""
from Field.sa_kerbs import *
from Field.sa_clearance import shape,passes

def run(version,ids=(),factory=Streets):
    if not re.fullmatch('[a-z0-9-]+',version):raise ValueError('Unsafe version')
    result=RESULTS/f'summary-sa-streets-{version}.json'
    if result.exists():raise FileExistsError(result)
    sites,plans=manifest()
    if not ids:ids=range(len(plans))
    cases=[]
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        network=factory(mesh);volumes()
        for k in ids:
            origin,vehicles,goals=inputs(k)
            row=dict(index=k,plan=plans[k],connected=False,checked=False)
            try:
                if hasattr(network,'propose'):
                    path,ride,meta=network.propose(nav,surface,origin,vehicles,goals,diagnostic=True)
                else:path,ride,meta=network.solve(nav,surface,origin,vehicles,goals)
                audit=shape(network,ride,meta)
                good=passes(audit)
                if xy(path['end'],goals[-1])>.05 or path['vehicle']!=vehicles[plans[k]['pickup']]:
                    raise RuntimeError('Different endpoints')
                row.update(connected=True,checked=good,planning=meta['planning'],metres=scale(ride.total),road=audit,
                    bridgeLinks=meta['axis'].get('bridgeSurvey'),survey=meta['axis'].get('survey'),
                    nodes=len(meta['axis']['nodes']),approach=meta['approach'],tail=meta['departure'])
                print('route',k,'supported'if good else'uncertain',row['metres'],audit['turns'],row['planning'],flush=True)
            except ValueError as ex:
                row.update(reason=str(ex)[:230])
                print('declined',k,row['reason'],flush=True)
            cases.append(row)
    ok=[q for q in cases if q['connected']];checked=[q for q in ok if q['checked']]
    report=dict(version=version,source=digest(MANIFEST),cases=cases,links=network.links,
        total=len(cases),geometry=len(ok),checked=len(checked),sumMetres=scale(sum(q['metres']for q in checked)),
        planning=stats([q['planning']for q in ok]),limits='Planning only. Observer tests a rectangular vehicle footprint, static drive support and signed paint. Unmarked road sections remain approximate. No city drive or medium transfer guarantee.')
    write(result,report)
    print('planned',report['geometry'],report['checked'],report['total'],report['sumMetres'],flush=True)
    return report
if __name__=='__main__':run(sys.argv[1],list(map(int,sys.argv[2:])))
