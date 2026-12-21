"""ANP3 clip comparison for local test playback. Compare by bone id, never by record order.
Local keys are consumed directly. No redistributed game assets, synthetic gait or pose curves.
"""
from Field.sa_inputs import *
from dataclasses import dataclass

@dataclass
class Clip:
    name:str
    header:bytes
    tracks:dict
    def sync(self,other):
        if self.name!=other.name or set(self.tracks)!=set(other.tracks):return False
        return all(self.tracks[k][24:]==other.tracks[k][24:] for k in self.tracks)
    def frame_count(self):
        return struct.unpack_from('<I',self.tracks[0],28)[0] if 0 in self.tracks else None
    def encoded(self,source):
        if set(self.tracks)!=set(source.tracks):raise ValueError('Different skeleton')
        # Preserve the engine's names and order. The source bank stores both arms in reverse order.
        return (self.header[:24]+source.header[24:]+
                b''.join(self.tracks[i][:24]+source.tracks[i][24:]for i in self.tracks))
def parse(data,mobile=False):
    if data[:4]!=b'ANP3':raise ValueError('Expected an ANP3 animation block')
    n=struct.unpack_from('<I',data,28 if mobile else 32)[0]
    start=36;bank={}
    if not 0<n<400:raise ValueError('Bad bank length')
    for _ in range(n):
        name,total,size,flags=struct.unpack_from('<24s3I',data,start)
        name=name.split(b'\0')[0].decode('ascii').lower()
        if not 0<total<100 or not name or name in bank:raise ValueError('Bad clip directory')
        first=start;start+=36;keys={}
        for j in range(total):
            code,num,bone=struct.unpack_from('<3I',data,start+24)
            if code not in(1,2,3,4)or num>4096:raise ValueError((code,num))
            block=36+(0,20,32,10,16)[code]*num
            if start+block>len(data):raise ValueError('Truncated frames')
            # Some vehicle-only clips store unnamed nodes as UINT_MAX. Preserve their order unchanged.
            if bone==0xffffffff:bone=(j,data[start:start+24].split(b'\0')[0].lower())
            if bone in keys:raise ValueError('Ambiguous bone id')
            keys[bone]=data[start:start+block];start+=block
        if start-first!=36+36*total+size:raise ValueError('Bad clip size')
        bank[name]=Clip(name,data[first:first+36],keys)
    return bank

def bike_bank():
    with (SOURCE_GAME/'models/gta3.img').open('rb') as f:
        head=f.read(8)
        if head[:4]!=b'VER2':raise ValueError('Unknown world archive')
        for _ in range(struct.unpack_from('<I',head,4)[0]):
            offset,size,fl,n=struct.unpack('<IHH24s',f.read(32))
            if n.split(b'\0')[0].lower()==b'bikev.ifp':
                f.seek(offset*2048)
                return parse(f.read(size*2048))
    raise ValueError('Missing scooter animation')

def motion():
    old=SOURCE_GAME/'anim/ped.ifp'
    walk=MOTION/'ped.ani';bike=MOTION/'bikev.ani'
    audit=read(STAND/'source-runtime-audit.json')['movement']['sourceAssets']
    for f in (walk,bike):
        if digest(f)!=audit[f.name]['sha256']:raise ValueError('New mobile files')
    base=old.read_bytes()
    pc=parse(base);mobile=parse(walk.read_bytes(),True)
    drive=bike_bank();ride=parse(bike.read_bytes(),True)
    common=sorted(set(pc)&set(mobile))
    same=[k for k in common if pc[k].sync(mobile[k])]
    different=[k for k in common if set(pc[k].tracks)!=set(mobile[k].tracks)]
    chosen=[k for k in common if k.startswith(('walk','run','sprint','turn_'))and k not in different]
    changed=[k for k in chosen if k not in same]
    if set(ride)!=set(drive)or not all(ride[k].sync(drive[k])for k in ride):raise ValueError('Scooter motion drift')
    # Only the tested locomotion clips use matching bone layouts. Other animation families are left alone.
    body=b''.join(orig.encoded(mobile[name]if name in chosen else orig)for name,orig in pc.items())
    data=base[:4]+struct.pack('<I',len(body)+28)+base[8:36]+body
    result=parse(data)
    if list(pc)!=list(result)or not all(v.sync(mobile[k]if k in chosen else pc[k])for k,v in result.items()):raise ValueError('Track audit failed')
    path=NATIVE/'test-input';path.mkdir(exist_ok=True)
    file=path/'ped.ifp';file.write_bytes(data)
    return {'anim/ped.ifp':file},dict(sources={f.name:digest(f)for f in (old,walk,bike)},result=digest(file),
        engine=len(pc),client=len(mobile),shared=len(common),identicalBefore=len(same),
        incompatibleSkeletons=len(different),engineOnly=sorted(set(pc)-set(mobile)),
        covered=chosen,updated=changed,bikeMatching=sorted(ride),
        rootFrames={k:[pc[k].frame_count(),mobile[k].frame_count(),result[k].frame_count()] for k in chosen},
        skippedLocomotion=[k for k in different if k.startswith(('walk','run','sprint','turn_'))],
        scope='Sampled transforms only. Runtime control laws and motion mixing require independent evidence.')
if __name__=='__main__':
    overlay,a=motion();save('sa-motion',a)
    print(a['engine'],a['shared'],a['identicalBefore'],len(a['covered']),len(a['updated']),len(a['bikeMatching']),a['skippedLocomotion'])
