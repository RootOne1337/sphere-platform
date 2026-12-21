"""Short diagnostic replay from recorded simulator camera poses. No archive frames are copied."""
from coverage_capture import *
import subprocess,math,bisect
def main():
 loop='--loop' in sys.argv
 data=read(RES/('summary-cycle-k01-fog-loop-258s.json' if loop else 'summary-cycle-k01-day.json'))
 rows=data['trace'];times=[v['t'] for v in rows]
 assert data['result']=='arrived'
 out=RES/('cycle-k01-fog.webm' if loop else 'cycle-k01.webm')
 ff=TEMP/'browser/ffmpeg-1013/ffmpeg-win64.exe'
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='film-',ignore_cleanup_errors=True) as temp,sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   p=openpage(ctx);p.locator('#area').select_option('k01');preview(p,data['weather'])
   p.evaluate("""data=>{
    const {assets:a,cameraCanvas:cam}=window.inspectView(),c=document.createElement('canvas'),g=c.getContext('2d');
    c.width=1920;c.height=1080;
    const rect=(x,y,w,h,r,color)=>{g.fillStyle=color;g.beginPath();g.roundRect(x,y,w,h,r);g.fill()};
    const text=(s,x,y,sz,fg='#f5fbff',bold=500)=>{g.font=bold+' '+sz+'px "Segoe UI",sans-serif';g.fillStyle=fg;g.fillText(s,x,y)};
    const aqua='#54f5d2',base='#081620e8',muted='#bbccdb';
    window.drawReplay=({xyz,t,d,track,err})=>{
     a.draw(xyz);g.drawImage(cam,0,0);
     rect(46,45,652,114,19,base);rect(68,69,6,66,3,aqua);
     text('SPHERE   /   НАВИГАЦИЯ     •     K01',96,93,24,aqua,700);
     text(data.loop?'Повтор по телеметрии   /   6 точек   /   ×10':'Повтор по телеметрии   /   5 точек   /   ×5',96,133,26);
     rect(1474,45,400,197,17,base);
     text('КВАРТАЛ У КРЕМЛЯ',1498,84,21,muted,650);
     function point(u){return [1509+(u[0]-550)*8,103+(689-u[1])*6]}
     function line(xs,col,w){g.beginPath();xs.forEach((v,i)=>g[i?'lineTo':'moveTo'](...point(v)));g.strokeStyle=col;g.lineWidth=w;g.stroke()}
     line(data.stops,'#91a7ba',3);line(track,aqua,5);
     for(const pt of data.stops){const [x,y]=point(pt);g.beginPath();g.arc(x,y,6,0,7);g.fillStyle='white';g.fill()}
     const [x,y]=point(xyz);g.beginPath();g.arc(x,y,10,0,7);g.fillStyle=aqua;g.fill();g.strokeStyle='#08202b';g.lineWidth=3;g.stroke();
     rect(46,916,1828,117,18,base);
     text(data.loop?'ОФЛАЙН-СТЕНД    •    ТУМАН':'ОФЛАЙН-СТЕНД    •    ДЕНЬ',78,970,24,muted,600);
     text(t.toFixed(1)+' с',599,971,32);text(d.toFixed(1)+' / '+data.distance.toFixed(2).replace('.',',')+' м',857,971,32,aqua,650);
     text('Ошибка позиции   '+(100*err).toFixed(0)+' см',1333,971,30);
     rect(78,998,1762,6,3,'#415160');rect(78,998,Math.max(3,1762*d/data.distance),6,3,aqua);
     return c.toDataURL('image/jpeg',.93).split(',')[1]
    }
   }""",dict(stops=data['stops'],distance=data['distance'],loop=loop))
   fps=24;start=times[0] if loop else 8.454;count=528 if loop else 312
   cmd=[str(ff),'-hide_banner','-loglevel','error','-y','-f','image2pipe','-framerate',str(fps),'-c:v','mjpeg','-i','pipe:0','-an','-vcodec','libvpx-vp9','-pix_fmt','yuv420p','-b:v','3500k','-crf','30','-deadline','realtime','-cpu-used','5','-threads','3','-row-mt','1','-f','webm',str(out)]
   with subprocess.Popen(cmd,stdin=subprocess.PIPE,cwd=HOME) as proc:
    for frame in range(count):
     t=start+(times[-1]-start)*frame/(count-1)
     i=min(len(rows)-1,bisect.bisect_right(times,t))
     lo,hi=rows[i-1:i+1]
     ratio=(t-lo['t'])/(hi['t']-lo['t'])
     pose=[u+ratio*(math.remainder(v-u,math.tau) if j==3 else v-u) for j,(u,v) in enumerate(zip(lo['truth'],hi['truth']))]
     b=p.evaluate('d=>drawReplay(d)',dict(xyz=pose,t=t,d=lo['traveledM']+ratio*(hi['traveledM']-lo['traveledM']),track=[v['truth'] for v in rows[:i]]+[pose],err=hi['error'][0]))
     jpg=base64.b64decode(b)
     if frame==130:out.with_suffix('.jpg').write_bytes(jpg)
     proc.stdin.write(jpg)
     if frame%60==0:print(frame,flush=True)
    proc.stdin.close()
    if proc.wait()!=0:raise ValueError('Encoder error')
   assert out.stat().st_size<16*1024**2
  finally:ctx.close()
 import cv2
 cap=cv2.VideoCapture(str(out));n=0
 while True:
  ok,img=cap.read()
  if not ok:break
  assert img.shape[:2]==(1080,1920);n+=1
 cap.release()
 assert n==count
 print(n,out.stat().st_size,digest(out),flush=True)
if __name__=='__main__':main()
