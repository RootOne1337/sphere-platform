"""Encode a bounded Full HD observer clip with frame-accurate telemetry and no intermediate images."""
from Field.observer import *
from Field.arc import angle
import hashlib

WORK={
 'walk':('quarter-material','day','АРЗАМАС','Пешком',72),
 'corner':('dock-0','day','НИЖНИЙ','Повороты',110),
 'right':('outer-north','day','НИЖНИЙ','Правая полоса',110)
}
HUD=r"""({area,action,count,bike,stations})=>{
    const canvas=document.createElement('canvas'),g=canvas.getContext('2d');
    canvas.width=1920;canvas.height=1080;
    const rect=(x,y,w,h,r,c)=>{g.fillStyle=c;g.beginPath();g.roundRect(x,y,w,h,r);g.fill()};
    const label=(t,x,y,size,c='#fff',weight=500)=>{
        g.fillStyle=c;g.font=weight+' '+size+'px "Segoe UI",sans-serif';g.fillText(t,x,y)};
    const value=(n,dec=1)=>n.toFixed(dec).replace('.',',');
    field.film=(row,i)=>{
      field.actor.draw(row);g.drawImage(field.actor.screen,0,0);
      const accent=bike?'#ffbf78':'#84ecd8',ink='#0b1720df',muted='#c4d2d9';
      rect(46,43,398,117,18,ink);
      g.beginPath();g.arc(77,76,6,0,Math.PI*2);g.fillStyle=accent;g.fill();
      label(area+'   /   '+action,95,84,21,accent,650);
      label(value(row.v*(bike?3.6:1),bike?1:2),70,137,38,'#f8fafc',650);
      label(bike?'км/ч':'м/с',167,135,22,muted);
      label(value(row.progress)+' м',254,135,25,'#f3f5f8',600);
      rect(1498,43,376,74,16,ink);
      label('СТЕНД',1523,89,21,muted,650);label('× 1',1625,89,22,'#f3f5f8',650);
      label(bike?'Руль  '+value(row.steer*180/Math.PI)+'°':'Точка  '+(row.goal+1)+' / '+stations,1691,89,21,accent,650);
      if(row.fix) {
        const f=row.fix,c=f.ok?'#83e9cc':'#ffc17b',left=76;
        rect(46,909,534,121,18,ink);
        label(f.ok?'КАМЕРА   /   '+f.hz+' Гц':'ПРОПУСК КАДРА',left,946,20,c,700);
        label('Сверка  '+f.id,384,946,20,muted,550);
        label('Опорных точек  '+f.n,left,987,23,'#fff',550);
        label('Ошибка  '+value(f.error)+' см',341,987,23,'#fff',550);
        rect(left,1004,474,4,2,'#48555b');
        rect(left,1004,474*f.age,4,2,c);
      }
      if(row.stripe){
        const k=row.stripe;
        rect(1374,909,500,121,18,ink);
        label(k.label,1402,953,26,accent,650);
        label('От оси  '+value(k.offset,2)+' м',1402,998,22,muted,550);
        label('Наклон  '+value(k.lean)+'°',1645,998,22,'#fff',550);
      }
      return canvas.toDataURL('image/jpeg',.946).split(',')[1];
    };
}"""

def verify(path,count):
    cap=cv2.VideoCapture(str(path))
    frames=0;bad=0;last=None;change=[];black=0
    fps=cap.get(cv2.CAP_PROP_FPS)
    while True:
        valid,im=cap.read()
        if not valid:break
        if im.shape!=(1080,1920,3):bad+=1
        check=cv2.resize(im[170:990,50:1870],(144,80),interpolation=cv2.INTER_AREA).astype(float)
        if check.mean()<4 or check.std()<3:black+=1
        if last is not None:change.append(np.mean(abs(check-last)))
        last=check;frames+=1
    cap.release()
    if frames!=count or abs(fps-30)>.05 or bad or black:raise ValueError((frames,fps,bad,black))
    return dict(frames=frames,fps=fps,size=[1920,1080],change=stats(change),missing=bad,blank=black,
                bytes=path.stat().st_size,sha256=digest(path))

def render(label):
    name,weather,area,action,cover=WORK[label]
    job=read(CACHE/(name+'-frames.json'))
    rows=job['frames'];meta=job['meta']
    if digest(RUNS/(name+'.npz'))!=meta['trace']:raise ValueError('Stale trace')
    if len(rows)>600 or len(rows)<60:raise ValueError('Invalid clip duration')
    out=RUNS/f'field-{label}.webm';temp=out.with_suffix('.encoding.webm')
    poster=out.with_suffix('.jpg')
    if out.is_symlink()or temp.is_symlink()or poster.is_symlink():raise RuntimeError('Unexpected output link')
    ff=TEMP/'browser/ffmpeg-1013/ffmpeg-win64.exe'
    with viewer() as p:
        load=load_area(p,rows[len(rows)//2]['pos'],weather)
        print(name,load,flush=True)
        if load['detailRadius']!=960 or load['anisotropy']<8:raise ValueError('Unexpected graphics quality')
        mount(p,meta['mode'])
        lengths=stats(p.evaluate('rows=>rows.map(row=>field.actor.draw(row,true))',rows))
        print('stretch',lengths,flush=True)
        if lengths['max']>1.025:raise ValueError('Anatomical constraint exceeded')
        p.evaluate(HUD,dict(area=area,action=action,count=len(rows),bike=meta['mode']=='bike',
                            stations=len(read(RUNS/(name+'.json'))['stations'])))
        cmd=[str(ff),'-hide_banner','-loglevel','error','-y','-f','image2pipe','-framerate','30',
             '-c:v','mjpeg','-i','pipe:0','-an','-vcodec','libvpx-vp9','-pix_fmt','yuv420p',
             '-b:v','5400k','-crf','25','-deadline','realtime','-cpu-used','5','-threads','3',
             '-row-mt','1','-f','webm',str(temp)]
        start=time.perf_counter()
        with subprocess.Popen(cmd,stdin=subprocess.PIPE,cwd=HOME) as proc:
            for i,row in enumerate(rows):
                jpg=base64.b64decode(p.evaluate('([r,i])=>field.film(r,i)',[row,i]))
                if i==cover:still=jpg
                proc.stdin.write(jpg)
                if i%90==0:print('frame',i,round(time.perf_counter()-start,1),flush=True)
            proc.stdin.close()
            if proc.wait()!=0:raise RuntimeError('Encoder failed')
    if temp.stat().st_size>16*2**20:raise ValueError('Check bitrate')
    verification=verify(temp,len(rows))
    temp.replace(out);poster.write_bytes(still)
    cam=np.array([v['camera'] for v in rows]);target=np.array([v['aim']for v in rows])
    bearing=np.unwrap(np.arctan2(*(target-cam)[:,:2].T[::-1]))
    report=dict(trace=meta,simulation=True,speed=1.,weather=weather,graphics=load,
          maxBoneRatio=lengths['max'],cameraRateDeg=stats(abs(np.degrees(np.diff(bearing))*30)),
          media=verification,posterSHA=digest(poster),observer=True)
    write(RUNS/(out.stem+'-check.json'),report)
    print(out.name,verification['frames'],verification['bytes'],flush=True)
if __name__=='__main__':
    for label in sys.argv[1:]or WORK:render(label)
