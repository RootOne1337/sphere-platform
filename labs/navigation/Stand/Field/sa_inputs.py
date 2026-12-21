"""Read the preserved 16.116.0 tables and feed shared fields only to an ephemeral test run.
The source game, cache mirror, packaged scenarios and all images are immutable.
"""
from Field.sa_session import GAME,CLEAN,NATIVE
from Field import *
import struct,hashlib,copy,subprocess,re
from scripts.pilot.world_map_lab.build_classic_scenario import build

SOURCE_GAME=GAME['range'][0]
COMPILER=NET/'journey/native-kremlin/compiler/gta3sc.exe'
MOTION=MOBILE.parent/'motion-source-16.116.0'
SKY_FIELDS=(
  'AmbientRGB','AmbientPhysicalRGB','DirectionalRGB','SkyTopRGB','SkyBottomRGB','SunCoreRGB','SunCoronaRGB',
  'SunSize','SpriteSize','SpriteBrght','Shad','LightShad','PoleShad','FarClip','FogStart','LightGnd',
  'CloudRGB','FluffyBottomRGB','WaterRGBA','PostFX1ARGB','PostFX2ARGB')
def tcrow(d):
    values=[]
    for field in SKY_FIELDS:
        value=d[field]
        a=value if isinstance(value,list)else[value]
        if len(a)!=(4 if field.endswith(('RGBA','ARGB'))else 3 if field.endswith('RGB')else 1):raise ValueError(field)
        if not np.all(np.isfinite(a)):raise ValueError('Non-finite light setting')
        values.extend(a)
    if len(values)!=48:raise ValueError('Bad weather mapping')
    return values

def split_table(path):
    lines=path.read_text('latin1').splitlines()
    body=[i for i,line in enumerate(lines)if line.strip()and not line.lstrip().startswith(('/',';','#'))]
    if len(body)!=23*8:raise ValueError('Unknown timecycle table')
    return lines,body

def mobile_light(folder):
    src=SOURCE_GAME/'data/timecyc.dat'
    extra=SOURCE_GAME/'data/timecycp.dat'
    data=MOBILE/'data/timecyc.json'
    groups=read(data)
    if len(groups)!=22 or any(len(g)!=8 for g in groups):raise ValueError('Unexpected slots')
    lines,body=split_table(src);fallback,valid=split_table(extra)
    audit=[];exceptions=[]
    for n,slot in enumerate(i for g in groups for i in g):
        values=tcrow(slot)
        base=lines[body[n]].split()
        if len(base)!=51:
            exceptions.append([n,len(base)])
            base=fallback[valid[n]].split()[:51]
        if len(base)!=51:raise ValueError('No valid trailing columns')
        before=list(map(float,base[:48]))
        # The engine has three extra parameters with no corresponding client field.
        line=[str(int(v))if float(v).is_integer()else format(v,'.8g')for v in values]+base[48:]
        lines[body[n]]=' '.join(line)
        audit.append(dict(group=n//8,slot=n%8,changed=int(np.count_nonzero(~np.isclose(values,before))),
                          original=before[27:29],mobile=values[27:29]))
    path=folder/'timecyc.dat'
    path.write_bytes(('\r\n'.join(lines)+'\r\n').encode('latin1'))
    parsed,indices=split_table(path)
    for n,slot in enumerate(i for g in groups for i in g):
        row=list(map(float,parsed[indices[n]].split()))
        if len(row)!=51 or not np.allclose(row[:48],tcrow(slot),rtol=1.e-6,atol=1.e-6):
            raise ValueError('Timecycle conversion mismatch')
    return path,dict(original=digest(src),mobile=digest(data),table=digest(path),groups=len(groups),slots=len(audit),mapped=48,
        fields=SKY_FIELDS,modifiedSlots=sum(k['changed']>0 for k in audit),repairedShortRows=exceptions,
        day=audit[12],unmapped={'SkyUnderRGB':'eight slots in group 3','pcOnly':'3 trailing fields; extra colours 2 kept'},
        nonEquivalent=['lighting model','postprocessing','particles','dynamic weather','client draw limits'])

def moped(folder):
    src=SOURCE_GAME/'data/handling.cfg';mobile=MOBILE/'data/handling.cfg'
    lines=src.read_bytes().splitlines(keepends=True)
    source=mobile.read_bytes().splitlines()
    def indices(lines):
        return [i for i,q in enumerate(lines)if re.match(rb'^\s*(?:!\s+)?MOPED\s+',q)]
    left=indices(lines);right=indices(source)
    if len(left)!=2 or len(left)!=len(right):raise ValueError('Moped records missing')
    changes=[]
    for a,b in zip(left,right):
        old=lines[a].split();new=source[b].split()
        if len(old)!=len(new)or old[:2]!=new[:2]:raise ValueError('Incompatible handling version')
        for k,(x,y)in enumerate(zip(old,new)):
            if x!=y:changes.append([k,x.decode(),y.decode()])
        lines[a]=source[b].strip()+b'\r\n'
    if changes!=[[3,'5.0','10.0']]:raise ValueError('Reaudit new vehicle definitions')
    out=folder/'handling.cfg';out.write_bytes(b''.join(lines))
    parsed=out.read_bytes().splitlines()
    if [parsed[i].split()for i in indices(parsed)]!=[source[i].split()for i in right]:raise ValueError('Moped data mismatch')
    def vehicle(d):
        return next(v.lower().replace(' ','').replace('\t','')for v in (d/'data/vehicles.ide').read_text('latin1').splitlines()if v.startswith('462,'))
    if vehicle(SOURCE_GAME)!=vehicle(MOBILE):raise ValueError('Different model reference')
    return out,dict(original=digest(src),mobile=digest(mobile),table=digest(out),vehicle=vehicle(MOBILE),changes=changes,
                    matchingLines=2,dragField='fDragMult',collisionResponse='mobile physics.json has no equivalent engine table')

def tables():
    root=NATIVE/'test-input';root.mkdir(exist_ok=True)
    tc,a=mobile_light(root);cfg,b=moped(root)
    return {'data/handling.cfg':cfg,'data/timecyc.dat':tc},dict(build=read(STAND/'source-runtime-audit.json')['clientVersion'],light=a,handling=b)

def scene_overlay(folder):
    return {'data/script/'+n:folder/n for n in ('main.scm','script.img')}

def ride_start(back=.45,side=1.6):
    data=read(SOURCE_GAME/'sphere-route.json')
    bike=data['vehicle']
    point=[bike[0]-back,bike[1]+side,bike[2]]
    data['start']=point
    data['legs'][0].update(path=[point,bike],length=math.dist(point,bike))
    return data

def scenario(name,route,hour=12,weather=1,driver=None,*,traffic_test=False):
    if not re.fullmatch('[a-z0-9-]+',name)or hour not in range(24)or weather not in range(20):raise ValueError('Bad fixture')
    config=dict(route=route,hour=hour,weather=weather,driver=driver)
    if traffic_test:config.update(environment='navigation-course-v1')
    key=hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:14]
    path=NATIVE/(name+'-'+key)
    if not (path/'checked.json').exists():
        data=NATIVE/(name+'-'+key+'.json');write(data,route)
        if not path.exists():build(data,COMPILER,path,actor_camera=True)
        s=(path/'main.sc').read_text('ascii')
        s=re.sub(r'SET_TIME_OF_DAY \d+ \d+',f'SET_TIME_OF_DAY {hour} 0',s)
        s=re.sub(r'FORCE_WEATHER_NOW \d+',f'FORCE_WEATHER_NOW {weather}',s)
        if traffic_test:
            # Offline course only. The original campaign's locked region must not spawn police.
            if s.count('SET_PLAYER_CONTROL player 1')!=1:raise ValueError('Different course initialisation')
            s=s.replace('SET_PLAYER_CONTROL player 1','SET_MAX_WANTED_LEVEL 0\nSET_PLAYER_CONTROL player 1')
        if driver is not None:
            dy,dz,pitch=driver
            if not (-.5<=dy<.55 and .65<=dz<=1.5 and -33<=pitch<=10):raise ValueError('Invalid rider lens')
            target=dz+math.tan(math.radians(pitch))*(8.5-dy)
            s=re.sub('ATTACH_CAMERA_TO_VEHICLE scooter .*',f'ATTACH_CAMERA_TO_VEHICLE scooter 0.0 {dy:.4f} {dz:.4f} 0.0 8.5 {target:.5f} 0.0 1',s)
        # Recompile the lab mission only. The runtime still owns position, collision and animation.
        (path/'main.sc').write_text(s,'ascii')
        for args in (['compile','--config=gtasa','--guesser','main.sc','-o','main.scm'],
                     ['decompile','--config=gtasa','--guesser','-emit-ir2','main.scm','-o','main.ir2']):
            subprocess.run([str(COMPILER),*args],cwd=path,check=True)
        ir=(path/'main.ir2').read_text('utf8')
        if any(q in ir for q in ('SET_CHAR_COORDINATES','SET_CAR_COORDINATES','WARP_CHAR','SET_FIXED_CAMERA_POSITION','SET_CAR_FORWARD_SPEED','SET_CHAR_VELOCITY')):raise ValueError('Forbidden actor override')
        if ir.count('SET_MAX_WANTED_LEVEL')!=int(traffic_test) or 'SET_CHAR_HEALTH'in ir:raise ValueError('Invalid course profile')
        if ir.count('ATTACH_CAMERA_TO_CHAR')!=2 or ir.count('ATTACH_CAMERA_TO_VEHICLE')!=1:raise ValueError('Bad camera binding')
        write(path/'checked.json',dict(route=digest(data),hour=hour,weather=weather,driver=driver,courseOnly=traffic_test,
              files={n:digest(path/n)for n in ('main.sc','main.scm','script.img','main.ir2')}))
    audit=read(path/'checked.json')
    for fname,value in audit['files'].items():
        if digest(path/fname)!=value:raise ValueError('Fixture changed')
    return scene_overlay(path),audit
if __name__=='__main__':
    overlay,a=tables();save('sa-inputs',a)
    print(a['light']['day'],a['light']['repairedShortRows'],a['handling']['changes'])
