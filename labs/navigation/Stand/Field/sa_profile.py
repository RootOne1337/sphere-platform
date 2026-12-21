"""Bounded input profiles for local verification. All source trees are read-only."""
from Field.sa_motion import motion
from Field.sa_inputs import *
from Field.sa_session import MODNAME

LEGACY_IDE=CLEAN/'world-release-mods'/MODNAME/'brworld.ide'
IDE=SOURCE_GAME/'data/maps/brworld/brworld.ide'
LEAVES={'b001499':16797,'b015681':4699}
def leaf_order():
    """Order the two confirmed cutouts after opaque objects. Do not change their range or geometry."""
    if digest(IDE)!='3e7ea048c613d50e3f3e6728db9395cbfb06863232bb112db2957d24528fe7e2':
        raise ValueError('Recheck foliage IDs against this build')
    src=IDE.read_bytes()
    lines=src.splitlines(keepends=True)
    found={}
    for i,line in enumerate(lines):
        parts=[s.strip()for s in line.decode('ascii').split(',')]
        if len(parts)<2 or parts[1]not in LEAVES:continue
        model=parts[1]
        if parts!=[str(LEAVES[model]),model,'brd01001c','80','1'] or model in found:raise ValueError(parts)
        lines[i]=re.sub(rb'1(?=\s*$)',b'5',line)
        found[model]=dict(id=int(parts[0]),rangeMetres=int(parts[3]),before=1,after=5,pack=parts[2])
    if set(found)!=set(LEAVES):raise ValueError('Unexpected cutout set')
    out=b''.join(lines)
    if len(src)!=len(out)or sum(x!=y for x,y in zip(src,out))!=2:raise ValueError('Other bytes differ')
    path=NATIVE/'test-input';path.mkdir(exist_ok=True)
    f=path/'range-foliage.ide';f.write_bytes(out)
    return {'data/maps/brworld/brworld.ide':f},dict(sha256=digest(IDE),result=digest(f),changed=found)

def lighting(mode='base'):
    o,a=tables()
    if mode=='direct':return o,a
    if mode!='base':raise ValueError(mode)
    # PC postprocessing interprets these alpha values differently. Keep both profiles for A/B tests.
    lines,ix=split_table(o['data/timecyc.dat'])
    for j in ix[:176]:
        z=lines[j].split();z[40]=z[44]='0';lines[j]=' '.join(z)
    p=NATIVE/'test-input/tc-base-rgb.dat'
    p.write_text('\r\n'.join(lines)+'\r\n',encoding='latin1',newline='')
    o['data/timecyc.dat']=p
    a['light'].update(overlay=digest(p),disabled=['PostFX1ARGB.A','PostFX2ARGB.A'],scope='46 shared values per slot, not equivalent shaders')
    return o,a

def preset(foliage=True,light='base'):
    o,a=lighting(light)
    m,b=motion()
    f,c=leaf_order()if foliage else ({},None)
    return {**o,**m,**f},dict(tables=a,animations=b['result'],foliage=c)

def leaf_fixture(hour=12,weather=1):
    """Fixed regression at the marked shrub. The pose is never used for blind localization."""
    route=read(SOURCE_GAME/'sphere-route.json')
    point=[2647.067,-2419.638,21.957-.90]
    ahead=[point[0]+1.3326,point[1]-1.4908,point[2]]
    route['start']=point
    path=[point,ahead,route['vehicle']]
    route['legs'][0].update(path=path,length=length(path))
    return scenario('leaf',route,hour,weather)[0]

if __name__=='__main__':
    o,a=preset()
    save('sa-profile',a)
    print([k for k in o],a['foliage']['changed'])
