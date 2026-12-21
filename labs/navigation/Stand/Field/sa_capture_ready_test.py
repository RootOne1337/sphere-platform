"""Verify the actual headless recorder on a blank counter page without running an engine."""
import base64,tempfile,time
from pathlib import Path
import cv2,numpy as np
from playwright.sync_api import sync_playwright
from Field import HOME
from Field.sa_capture_ready import prepare
from probe import browse


def trial():
    with tempfile.TemporaryDirectory(dir=HOME/'temp',prefix='rec-',ignore_cleanup_errors=True)as local,sync_playwright()as pw:
        ctx=browse(pw,local)
        try:
            page=ctx.pages[0]
            ctx.route('**/*',lambda route:route.abort())
            page.set_content('<canvas id="screen" width="640" height="360"></canvas>')
            page.evaluate("""()=>{
                const c=document.querySelector('canvas').getContext('2d');
                window.colour=10;
                window.draw=()=>{
                  c.fillStyle='rgb('+[colour,colour,colour].join(',')+')';
                  c.fillRect(0,0,640,360);
                  c.fillStyle='white';c.fillRect((performance.now()/10)%640,0,2,20);
                };
                draw();setInterval(draw,27);
            }""")
            setup=prepare(page)
            assert not page.evaluate('()=>typeof window.sphereStopVideo==="function"')
            chunks=[]
            page.expose_function('saLocalChunk',lambda s:chunks.append(base64.b64decode(s)))
            page.wait_for_timeout(1200)
            page.evaluate('()=>{colour=100;draw()}')
            before=time.perf_counter()
            page.evaluate(page._sphere_record,'saLocalChunk')
            elapsed=time.perf_counter()-before
            page.wait_for_timeout(720)
            page.evaluate('()=>{colour=210;draw()}')
            page.wait_for_timeout(720)
            page.evaluate('()=>window.sphereStopVideo()')
            file=Path(local)/'counter.webm'
            file.write_bytes(b''.join(chunks))
            cap=cv2.VideoCapture(str(file),cv2.CAP_FFMPEG)
            values=[]
            try:
                while cap.isOpened():
                    ok,frame=cap.read()
                    if not ok:break
                    values.append(np.mean(frame[80:240]))
            finally:cap.release()
            print('record',setup,elapsed,len(values),float(min(values)),float(max(values)),flush=True)
            assert len(values)>15 and 80<min(values)<120 and 190<values[-1]<230
            assert elapsed<.55 and setup>2.
        finally:ctx.close()


if __name__=='__main__':trial()
