"""Short engineering replays, one encoded frame per actual physics tick."""
from Field.render import *
from Field.gait import clip
import subprocess

def mount(p,mode):
    for name in ('wardrobe','observer'):
        p.evaluate('()=>{'+(SOURCE/(name+'.mjs')).read_text(encoding='utf-8')+'\n}')
    p.evaluate("""mode=>{field.actor=field.observer(mode==='bike');
        field.snap=(row,w=1920)=>{const a=field.actor;
            const stretch=a.draw(row);let display=a.screen;
            if(w!==1920){const box=document.createElement('canvas');box.width=w;box.height=w*9/16;
                box.getContext('2d').drawImage(display,0,0,w,box.height);display=box}
            return [stretch,display.toDataURL('image/jpeg',.946).split(',')[1]];
        }}""",mode)

def preview(name,weather,indices):
    data=read(CACHE/(name+'-frames.json'));frames=data['frames']
    with viewer()as p:
        print(load_area(p,frames[len(frames)//2]['pos'],weather),flush=True)
        mount(p,data['meta']['mode'])
        print('stretch',stats(p.evaluate('rows=>rows.map(row=>field.actor.draw(row,true))',frames)),flush=True)
        for i in indices:
            row=frames[abs(i)]
            if i<0:
                # Optional side observer for seat and gait checks.
                r=dict(row);h=row['heading'];x,y,z=row['pos']
                r.update(camera=[x+3.4*math.sin(h),y-3.4*math.cos(h),z+1.00],aim=[x,y,z+.92])
                row=r
            peak,s=p.evaluate('r=>field.snap(r,960)',row)
            jpg=base64.b64decode(s)
            (CACHE/(name+f'-{i}.jpg')).write_bytes(jpg)
            print(i,peak,len(jpg),flush=True)
if __name__=='__main__':
    preview(sys.argv[1],sys.argv[2],list(map(int,sys.argv[3:])) or [30,110,180,240,330])
