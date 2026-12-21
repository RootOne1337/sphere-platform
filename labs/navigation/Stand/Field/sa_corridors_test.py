"""An unconfirmed plan must not reach the simulation, even with bridge support enabled."""
from Field.sa_kerbs import *
from Field.sa_corridors import NetworkAlternatives
from Field.sa_clearance import inspected,passes
from Field.sa_roads import audit
from Field.sa_smooth import checked
from Field.sa_buffer import improve
from Field.sa_checks import samples

def test(network,nav,surface,base,k):
    src,stock,goals=inputs(k)
    path,line,m=network.solve(nav,surface,src,stock,goals)
    inspected(network,line,m)
    line=checked(network,line,m,goals[:-1])
    line=improve(network,line,m,goals[:-1])
    assert passes(inspected(network,line,m))
    assert m['vehicleIndex']==manifest()[1][k]['pickup']
    assert xy(path['end'],goals[-1])<.05
    assert xy(line.p[0],stock[m['vehicleIndex']])<.02 and xy(line.p[-1],m['drop'])<.02
    road,paint=audit(dict(label='network',meta=m),base)
    assert road['sections']==m['axis']['sections']
    print(k,m['axis']['kind'],m['axis']['bridgeSurvey'],scale(line.total),m['clearance'],flush=True)
    return m

def main():
    with road_nav() as mesh,walking_mesh()as nav,pavement(nav)as surface:
        roads=NetworkAlternatives(mesh)
        volumes()
        assert test(roads,nav,surface,mesh,17)['axis']['bridgeSurvey']>0
        test(roads,nav,surface,mesh,45)
        for site in (0,30):
            report=test(roads,nav,surface,mesh,site)
            assert report['correction']['previous']['unsupported']>0.
            assert not report['clearance']['unsupported']
        # No diagnostic shape can leak into movement, irrespective of how many
        # options there are for this input.
        from unittest.mock import patch
        src,stock,goals=inputs(45)
        with patch('Field.sa_corridors.passes',return_value=False):
            try:roads.solve(nav,surface,src,stock,goals)
            except ValueError as ex:assert 'footprint' in str(ex)
            else:raise AssertionError('unsafe geometry')
            _,_,meta=roads.propose(nav,surface,src,stock,goals,diagnostic=True)
            assert meta['alternatives']==0
    print('PASS ordinary, bridge, footprint refusal and diagnostics',flush=True)

if __name__=='__main__':main()
