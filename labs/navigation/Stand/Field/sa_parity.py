"""Compare active lab streaming cell records to client placements and definitions.
No equality claim about proprietary mobile meshes, timing, shaders or server-side additions.
"""
from Field.sa_ground import IDE,BANK,MOBILE,img_directory
from Field import *
from scripts.pilot.world_map_lab.stream_world_cells import ROW,MAGIC
from collections import defaultdict,Counter
import re,struct

ROOT=MOBILE/'data/maps'
PACK=BANK/'brcells.img'
def rows(paths,sections):
    for p in sorted(paths):
        section=''
        for line in p.read_text('latin1').splitlines():
            text=line.partition('#')[0].partition(';')[0].partition('//')[0].strip()
            if text.lower()in sections:section=text.lower();continue
            if text.lower()=='end':section='';continue
            if section and text and text[0].isdigit():
                yield re.split('[,\\s]+',text),section,p.name

def defs(paths):
    found=defaultdict(set)
    dropped=0
    for a,s,_ in rows(paths,('objs','tobj','anim')):
        if s=='tobj':a=a[:-2]
        try:
            if len(a)==5 or (len(a)==6 and (s=='anim'or a[3]=='1')):
                found[int(a[0])].add((a[1].lower(),float(a[-2]),int(a[-1])))
            else:dropped+=1
        except ValueError:dropped+=1
    return {i:next(iter(v))for i,v in found.items()if len(v)==1},dropped+sum(len(v)!=1 for v in found.values())

def live(definitions=IDE):
    models,miss=defs([definitions])
    if miss:raise ValueError('Unrecognized IDE definitions')
    entries=img_directory(PACK)
    with PACK.open('rb') as f:
        for name,(_,off,n) in sorted(entries.items()):
            if not name.startswith('brcell')or not name.endswith('.ipl'):raise ValueError(name)
            f.seek(off);header=f.read(8);nrows=struct.unpack_from('<I',header,4)[0]
            if header[:4]not in (MAGIC,b'BRC2'):raise ValueError('Bad scene format')
            size=ROW.size+4*(header[:4]==b'BRC2')
            if nrows*size+8>n:raise ValueError('Truncated scene')
            buf=f.read(nrows*size)
            scene=[ROW.unpack_from(buf,j*size)for j in range(nrows)]
            for row in scene:
                posrot=row[:7];iid,world,lod=row[7:]
                if lod<-1 or lod>=len(scene):raise ValueError('Invalid LOD parent')
                lab,dist,flags=models[iid]
                if not re.fullmatch('b[0-9]{6}',lab):raise ValueError(lab)
                parent=int(models[scene[lod][7]][0][1:]) if lod>=0 else None
                yield int(lab[1:]),world,posrot,parent,dist,flags,iid

def placements():
    dropped=0
    for a,s,file in rows(ROOT.rglob('*.ipl'),('inst',)):
        try:
            if len(a)!=11 and not (len(a)==13 and file=='Event_Halloween26.ipl'):raise ValueError
            # Circuit files use draw distance, and event files scale, instead of an IPL parent index.
            row=int(a[0]),int(a[2]),tuple(map(float,a[3:10])),a[1].lower().startswith('lod'),a[1].lower()
        except ValueError:dropped+=1;continue
        yield row
    if dropped:yield None,dropped,None,None,None

def key(i,world,vec,loose=False):
    # Compare float32 source placements. Normalize quaternion sign only for approximate matches.
    if not loose:return (i,world,struct.pack('<7f',*vec))
    r=list(vec[3:]);sgn=-1 if r[max(range(4),key=lambda j:abs(r[j]))]<0 else 1
    return i,world,tuple(round(x*100)for x in vec[:3]),tuple(round(q*sgn*10000)for q in r)

def compare(definitions=IDE):
    refs,missing=defs(ROOT.rglob('*.ide'))
    links=defaultdict(set)
    for txt in (MOBILE/'data/lods.info').read_text('latin1').splitlines():
        c=txt.split(',')
        if len(c)==2 and all(v.strip().isdigit()for v in c):links[int(c[0])].add(int(c[1]))
    lod_models={j for a in links.values()for j in a}
    mobile=defaultdict(list);locations=Counter();skipped=0;names=defaultdict(set)
    for i,world,pos,lod,label in placements():
        if i is None:skipped=world;continue
        mobile[key(i,world,pos)].append((pos,lod,label))
        names[i].add(label);locations[world]+=1
    stream=Counter();hits=Counter();mismatch=Counter();regions=Counter();unmatched=[];items=Counter()
    records={};changes=Counter()
    def pair(row,other,tolerance):
        i,world,v,lod,distance,flags,lab=row
        pos,mlod,label=other
        hits[tolerance]+=1
        if world!=0:return
        hits['exterior']+=1
        regions[(math.floor(pos[0]/512),math.floor(pos[1]/512))]+=1
        if lod is not None:
            if lod in links.get(i,()):hits['mappedLod']+=1
            else:mismatch['otherParent']+=1
        elif i in links:mismatch['missingLink']+=1
        if i not in refs or refs[i][0]!=label or names[i]!={label}:
            mismatch['unresolvedDefinition']+=1;return
        _,target,opt=refs[i]
        if flags!=opt:
            mismatch['flags']+=1
            if flags==opt|4:mismatch['drawLastOnly']+=1
        if target!=distance:
            mismatch['range']+=1;changes[f'{distance:g} -> {target:g}']+=1
            if target>distance:mismatch['shorter']+=1
            else:mismatch['longer']+=1
        if lab in records and records[lab]!=(distance,target,flags,opt):raise ValueError('Conflicting definitions')
        records[lab]=(distance,target,flags,opt)
        items[lab]+=1
    for row in live(definitions):
        i,world,v=row[:3];stream[world]+=1
        options=mobile.get(key(i,world,v))
        if options:pair(row,options.pop(),'exact')
        else:unmatched.append(row)
    other=defaultdict(list)
    for (i,w,_),entries in mobile.items():
        for rec in entries:other[key(i,w,rec[0],True)].append(rec)
    removed=Counter();labLod=0;mobileLod=0
    for row in unmatched:
        i,w,v=row[:3];options=other.get(key(i,w,v,True))
        if options:pair(row,options.pop(),'approximate')
        else:
            removed[w]+=1
            if w==0 and i in lod_models:labLod+=1
    only=Counter()
    for (i,w,*_),entries in other.items():
        only[w]+=len(entries)
        if w==0:mobileLod+=sum(i in lod_models or q[1] for q in entries)
    if sum(stream.values())!=sum(removed.values())+hits['exact']+hits['approximate']:raise ValueError('Bad count')
    if sum(locations.values())!=sum(only.values())+hits['exact']+hits['approximate']:raise ValueError('Bad mobile count')
    summary=dict(source=digest(PACK),table=digest(definitions),mobile=digest(MOBILE/'asset-manifest.jsonl'),cells=len(img_directory(PACK)),
        current=sum(stream.values()),mobilePlacements=sum(locations.values()),exterior=stream[0],mobileExterior=locations[0],
        exact=hits['exact'],approximate=hits['approximate'],matchedExterior=hits['exterior'],regions=len(regions),
        linkedLod=hits['mappedLod'],onlyInLab=removed[0],ofWhichLabLod=labLod,onlyInMobile=only[0],ofWhichMobileLod=mobileLod,unreadPlacements=skipped,unresolvedDefinitions=missing,
        definitions=len(records),verifiedPlacements=sum(items.values()),differingDistances=sum(v[0]!=v[1]for v in records.values()),
        different=dict(mismatch),ranges=changes.most_common(12),
        limits='All client data/maps IPL tables, including optional packages. Compare by original id, interior, XYZ and quaternion with multiplicity. Approximate grouping to centimetre and 1e-4 quaternion components. LOD comparison checks the child and parent IDs against lods.info. Matching definitions do not certify rendered output.')
    return summary,records,items

if __name__=='__main__':
    from Field.sa_session import server_files,MODNAME
    from Field.sa_profile import LEGACY_IDE,leaf_order
    patched,_=leaf_order()
    origin,_=server_files('range',patched)
    active=origin['/game/data/maps/brworld/brworld.ide']
    if origin['/mods/'+MODNAME+'/brworld.ide']!=active:raise ValueError('Different definition tables')
    report,after,_=compare(active)
    previous,before,_=compare(LEGACY_IDE)
    if set(before)!=set(after)or report['differingDistances']:raise ValueError('Range regression')
    report['previous']=dict(sha256=previous['table'],models=previous['differingDistances'],
        affected=previous['different']['range'],ranges=previous['ranges'])
    save('sa-placements',report)
    for key,value in report.items():
        if key not in ('source','table','mobile','limits'):print(key,value)
