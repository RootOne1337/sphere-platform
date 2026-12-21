"""Read the preserved map's layered material table and feed an in-memory lab WebGPU pass.
The index contains checks and references only. No texture files are generated.
"""
from Field.sa_profile import *
from scripts.pilot.world_map_lab.browser_world_materials import layers
from scripts.pilot.world_map_lab.check_browser_materials import dictionary
from scripts.pilot.world_map_lab.compact_browser_textures import read_bindings
from scripts.pilot.world_map_lab.native_collisions import img_directory
from collections import defaultdict,Counter
from functools import lru_cache
import cv2,zlib,texture2ddecoder as tex
from scripts.pilot.world_map_lab.browser_mip_levels import chunks
BANK=SOURCE_GAME/'data/maps/brworld'
SHADER=SOURCE/'terrain.mjs'
SKY=SOURCE/'horizon.mjs'

def sources():
    files=defaultdict(list)
    with (MOBILE/'asset-manifest.jsonl').open('rt',encoding='utf8')as lines:
        for line in lines:
            if '.astc.bpc/'not in line:continue
            f=json.loads(line)
            if f['path'].startswith('packs/textures/')and f['path'].lower().endswith('.btx'):
                files[Path(f['path']).stem.lower()].append(f)
    return files

def astc(f):
    path=MOBILE/f['path']
    if path.resolve()!=path.absolute()or not path.resolve().is_relative_to(MOBILE):raise ValueError('Source must be local')
    buf=path.read_bytes()
    if hashlib.sha256(buf).hexdigest()!=f['sha256']:raise ValueError('Changed source '+path.name)
    k=buf.find(b'\xabKTX 11\xbb\r\n\x1a\n')
    if k<0:raise ValueError('No KTX')
    endian,_,_,_,fmt,_,w,h,_,_,faces,n,extra=struct.unpack_from('<13I',buf,k+12)
    types=[(4,4),(5,4),(5,5),(6,5),(6,6),(8,5),(8,6),(8,8),(10,5),(10,6),(10,8),(10,10),(12,10),(12,12)]
    code=fmt-0x93b0
    if endian!=0x04030201 or faces!=1 or not 0<=code<len(types) or w!=h or w not in (256,512):
        raise ValueError('Unsupported terrain layout')
    bw,bh=types[code];start=k+64+extra
    size=struct.unpack_from('<I',buf,start)[0]
    if size!=math.ceil(w/bw)*math.ceil(h/bh)*16 or start+4+size>len(buf):raise ValueError('Truncated mip')
    b=tex.decode_astc(buf[start+4:start+4+size],w,h,bw,bh)
    return np.frombuffer(b,'u1').reshape(h,w,4)

def materials(fd,off,n):
    fd.seek(off);blob=fd.read(n)
    if blob[:4]!=b'\x10\x00\x00\x00':raise ValueError('Expected DFF clump')
    # Walk typed RenderWare nodes. A binary search over vertices also finds spurious tags.
    for a,_,clump in chunks(blob[:12+struct.unpack_from('<I',blob,4)[0]]):
        for b,_,meshes in chunks(clump):
            if b!=26:continue
            for c,_,geom in chunks(meshes):
                if c!=15:continue
                for d,_,table in chunks(geom):
                    if d!=8:continue
                    for e,_,mat in chunks(table):
                        if e!=7:continue
                        for f,_,ext in chunks(mat):
                            if f!=3:continue
                            for tag,_,part in chunks(ext):
                                if tag!=0x120 or part[:4]!=b'\x09\0\0\0':continue
                                spec=layers(part)
                                if spec:yield 'land'+hashlib.sha256(part).hexdigest()[:18],spec

def fingerprint(data):
    if len(data)!=131072:raise ValueError('Different BC1 extent')
    return zlib.crc32(data)

def scan():
    models,_=read_bindings(IDE.read_text('ascii').splitlines())
    lookup={}
    for path in sorted(BANK.glob('*.img')):
        if path.name.startswith(('brw','brvis')):lookup.update(img_directory(path))
    byfile=defaultdict(list)
    for model,pack in models.items():
        if not pack.startswith('brvis')or model+'.dff' not in lookup:continue
        path,start,size=lookup[model+'.dff']
        byfile[path].append((start,size,model,pack))
    pairs={}
    for path,jobs in byfile.items():
        with path.open('rb') as fd:
            for start,size,model,pack in sorted(jobs):
                for name,spec in materials(fd,start,size):
                    pairs.setdefault((pack,name),dict(names=[],definition=spec))['names'].append(model)
    byfile=defaultdict(list)
    for pack in set(pack for pack,_ in pairs):
        path,start,size=lookup[pack+'.txd'];byfile[path].append((start,size,pack))
    for path,jobs in byfile.items():
        with path.open('rb') as fd:
            for start,size,pack in sorted(jobs):
                for name,offset,_ in dictionary(fd,start,size)[1]:
                    tag=(pack,name.decode('ascii'))
                    if tag not in pairs:continue
                    fd.seek(offset+24+76);kind,w,h,_=struct.unpack('<4sHHI',fd.read(12))
                    n=struct.unpack('<I',fd.read(4))[0]
                    if (kind,w,h,n)!=(b'DXT1',512,512,131072):continue
                    blk=fd.read(n)
                    pairs[tag].update(match=fingerprint(blk),sha256=hashlib.sha256(blk).hexdigest())
    return pairs

def mips(im):
    if im.shape[0]==256:
        # Store a 256-square source in a common layer without inventing detail.
        im=cv2.resize(im,(512,512),interpolation=cv2.INTER_NEAREST)
    result=[]
    while True:
        result.append(cv2.cvtColor(im,cv2.COLOR_BGRA2RGBA).tobytes())
        if len(im)==1:return b''.join(result)
        im=cv2.resize(im,None,fx=.5,fy=.5,interpolation=cv2.INTER_AREA)

class Terrain:
    def __init__(self,metres=8.,*,horizon=True):
        self.horizon=horizon
        if not 2.<=metres<=32.:raise ValueError('Unmeasured tile scale')
        start=time.perf_counter()
        self.requests=Counter()
        self.assets=sources()
        pairs=scan()
        self.names=sorted({n for d in pairs.values()for n,_ in d['definition'][:-1]if n})
        self.masks=sorted({d['definition'][-1][0]for d in pairs.values()})
        self.refs=self.names+self.masks
        for key in self.refs:
            if key not in self.assets:raise ValueError('No mobile texture '+key)
            choices=self.assets[key]
            if len(choices)>1 and any(not np.array_equal(astc(choices[0]),astc(d))for d in choices[1:]):
                raise ValueError('Ambiguous texture '+key)
        ids={k:j for j,k in enumerate(self.refs)}
        duplicate=defaultdict(list)
        for (_,name),d in pairs.items():
            if 'match'not in d:continue
            duplicate[d['match']].append(d)
        patches=[];bad=0;aliased=0
        for match,items in duplicate.items():
            if len(set(d['sha256']for d in items))>1 or len(set(d['definition']for d in items))>1:
                bad+=len(items);continue
            aliased+=len(items)-1
            q=items[0]['definition']
            if q[-1][1]!=1.0:raise ValueError('Unsupported mask scale')
            patches.append(dict(name=items[0]['names'][0],match=match,mask=ids[q[-1][0]],
                choice=[ids.get(n,-1)for n,_ in q[:4]],repeat=[round(float(m),6)for _,m in q[:4]]))
        missing=sum('match'not in d for d in pairs.values())
        if len(patches)+aliased+bad+missing!=len(pairs):raise RuntimeError('Bad coverage')
        self.spec=dict(patches=patches,palette=len(self.names),metres=metres)
        self.report=dict(total=len(pairs),models=len({n for d in pairs.values()for n in d['names']}),
                matched=len(patches)+aliased,ambiguous=bad,unavailable=missing,
                masks=len(self.masks),baseLayers=len(self.names),metresPerTile=metres,
                calibrated=False,manifest=digest(MOBILE/'asset-manifest.jsonl'),ide=digest(IDE),
                shader=digest(SHADER),sky=digest(SKY)if horizon else None,anchor='b031325',anchorMatches=sum(q['name']=='b031325'for q in patches),
                method='Verified source layers sampled in world XY. Original UV only for the mask. Skip ambiguous matches.',
                seconds=scale(time.perf_counter()-start))
        if self.report['anchorMatches']!=1:raise RuntimeError('Missing regression patch')
    def script(self):
        worker=SHADER.read_bytes()+b'\nlayerProbe('+json.dumps(self.spec,separators=(',',':')).encode()+b');'
        return worker+b'\n'+SKY.read_bytes()if self.horizon else worker
    def fetch(self,path):
        m=re.fullmatch(r'/terrain/([0-9]{1,5})',path)
        if not m or int(m[1])>=len(self.refs):return
        idx=int(m[1]);self.requests[idx]+=1
        return self.levels(idx)
    @lru_cache(maxsize=3)
    def levels(self,idx):return mips(astc(self.assets[self.refs[idx]][0]))
    def validate(self):
        dims=Counter()
        for name in self.refs:
            im=astc(self.assets[name][0])
            dims[len(im)]+=1
            if name in self.masks and len(im)!=512:raise ValueError('Small mask')
        self.report.update(checked=len(self.refs),sizes=dict(dims))
        return self.report
if __name__=='__main__':
    a=Terrain()
    print(a.report,flush=True)
    save('sa-terrain',a.validate())
    print('validated',a.report['sizes'],flush=True)
