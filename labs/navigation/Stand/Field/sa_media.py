"""Publish an indexed seekable copy of a local test capture without resampling the drive."""
from Field import *
from Field.sa_session import NATIVE
from Field.board_test import browse,sync_playwright
import hashlib,cv2,tempfile,subprocess,re,os

def stream(path):
 h=hashlib.sha256()
 v=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG,[cv2.CAP_PROP_FORMAT,-1])
 if not v.isOpened():raise RuntimeError('No stream')
 n=0;frames=[];last=-1;key=[]
 while True:
  ok,f=v.read()
  if not ok:break
  if len(f.shape)!=2 or f.shape[0]!=1:raise RuntimeError('Need packets')
  t=v.get(cv2.CAP_PROP_POS_MSEC)
  if t<=last:raise ValueError((t,last))
  if v.get(cv2.CAP_PROP_LRF_HAS_KEY_FRAME):key.append(t)
  frames.append(t);last=t
  h.update(len(f[0]).to_bytes(4,'little'));h.update(f);n+=1
 v.release()
 print(n,h.hexdigest(),frames[-1],len(key))
 return n,h.hexdigest(),frames

def publish(name,label):
    if any(not re.fullmatch('[a-z0-9-]+',v)for v in [name,label]):raise ValueError('Trial and output names')
    a=NATIVE/(name+'.webm')
    out=HOME/'reports'/(label+'.webm')
    info=read(RESULTS/f'summary-sa-{name}.json')['video'].copy()
    if out.exists()or (RESULTS/f'summary-{label}-media.json').exists():raise FileExistsError(out)
    if a.resolve()!=a.absolute()or out.resolve()!=out.absolute():raise RuntimeError('Invalid target path')
    if digest(a)!=info['sha256']:raise ValueError('Different source')
    tool=HOME/'cache/browser/ffmpeg-1013/ffmpeg-win64.exe'
    with tempfile.TemporaryDirectory(dir=HOME/'temp',prefix='media-',ignore_cleanup_errors=True)as local:
        b=Path(local)/'seek.webm'
        subprocess.run([str(tool),'-hide_banner','-loglevel','error','-n','-i',str(a),'-map','0:v:0','-c:v','copy',
                       '-r','24','-an','-reserve_index_space','65536','-f','webm',str(b)],check=True)
        x=stream(a);y=stream(b)
        if x!=y or x[0]!=info['frames']:raise ValueError('Different timestamps or video')
        tests=[round(float(info['duration'])*k,2)for k in (.97,.03,.50,.78)]
        with sync_playwright()as pw:
            ctx=browse(pw,str(Path(local)/'check'))
            try:
                page=ctx.pages[0]
                page.set_default_timeout(6200)
                page.goto(b.as_uri(),wait_until='domcontentloaded')
                page.wait_for_function('document.querySelector("video")?.readyState>=2')
                browser=page.evaluate('()=>{const v=document.querySelector("video");v.pause();return [v.duration,v.videoWidth,v.videoHeight]}')
                if abs(browser[0]-info['duration'])>.25 or browser[1:]!=[1920,1080]:raise ValueError(str(browser))
                for t in tests:
                    page.evaluate('t=>document.querySelector("video").currentTime=t',t)
                    page.wait_for_function('t=>{const v=document.querySelector("video");return !v.seeking&&v.readyState>=2&&Math.abs(v.currentTime-t)<.1}',arg=t)
            finally:ctx.close()
        info.update(original=info['sha256'],packets=x[1],sha256=digest(b),bytes=b.stat().st_size,
              browserSeeking=tests,description='All original video packets and timestamps verified before publishing the local index.')
        os.link(b,out)
        save(label+'-media',info)
        print('published',info['bytes'],info['sha256'])
if __name__=='__main__':publish(*sys.argv[1:])
