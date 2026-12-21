"""Run the supplied local sa-engine test build. No client patch, asset copy or remote listener."""
from Field import *
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import tempfile,threading,re
from urllib.parse import urlsplit,unquote
from playwright.sync_api import sync_playwright
from scripts.pilot.world_map_lab.browser_test_input import NO_POINTER_LOCK
from scripts.pilot.world_map_lab.record_native_journey import READY

CLEAN=NET/'journey/native-kremlin/browser-wasm-controls/runtime-research/clean-map-runtime'
LAB=Path('D:/SphereRouteLab')
MODNAME='br-game-profile'
GAME={
    'cells':(LAB/'black-russia-browser-cells-v1','cells-site','cell-mods'),
    'range':(LAB/'black-russia-world-native-source-range','range-site','world-release-mods'),
}
NATIVE=CACHE/'sa'
NATIVE.mkdir(exist_ok=True)
def server_files(profile,overlay=None,bone=False):
    game,site,mods=GAME[profile]
    paths={};entries=[]
    for base,key in ((CLEAN/site,''),(CLEAN/mods/MODNAME,'mods/'+MODNAME+'/'),(game,'game/')):
        if base.resolve(strict=True)!=base.absolute():raise RuntimeError('No indirect folders')
        web=('index.html','audio-worklet.js','loader.js','worker.js','mods.js','main.js','pkg/sa_game_bg.wasm','pkg/sa_game.js')
        for p in (base.rglob('*')if key else [base/name for name in web]):
            if p.is_symlink()or p.is_junction():raise RuntimeError('Unexpected link')
            if not p.is_file():continue
            if p.resolve(strict=True)!=p.absolute():raise RuntimeError('Indirect file')
            rel=p.relative_to(base).as_posix()
            if key=='game/':
                if rel.split('/')[0]not in ('anim','data','text','models','audio'):continue
                st=p.stat()
                entries.append(dict(path=rel,size=st.st_size,mtime=int(st.st_mtime)))
            paths['/'+key+rel]=p
    overlay=overlay or {}
    if set(overlay)-{'data/maps/brworld/brworld.ide','anim/ped.ifp','data/script/main.scm','data/script/script.img','data/handling.cfg','data/timecyc.dat','data/timecycp.dat','data/vehicles.ide'}:raise ValueError('Non-configuration override')
    for item in entries:
        rel=item['path']
        if rel in overlay:
            p=overlay[rel]
            if not p.resolve(strict=True).is_relative_to(NATIVE)or p.absolute()!=p.resolve():raise ValueError('Overrides must be lab files')
            paths['/game/'+rel]=p
            item.update(size=p.stat().st_size,mtime=int(p.stat().st_mtime))
    if any(paths.get('/game/'+k)!=p for k,p in overlay.items()):raise ValueError('Missing base file')
    if profile=='range' or 'data/maps/brworld/brworld.ide' in overlay:
        # The bundled mod also has a legacy capped copy. Match the actual game range file.
        paths['/mods/'+MODNAME+'/brworld.ide']=paths['/game/data/maps/brworld/brworld.ide']
    if bone:
        module=CACHE/'eye-build/wasm32-unknown-unknown/release/sphere_eye.wasm'
        for f in [SOURCE/'Eye/mod.toml',module]:
            if not f.is_file()or not f.resolve().is_relative_to(HOME)or f.absolute()!=f.resolve():raise ValueError('Invalid observer')
            paths['/mods/sphere-eye/'+f.name]=f
    paths['/']=paths['/index.html']
    return paths,json.dumps(sorted(entries,key=lambda x:x['path'])).encode()

@contextmanager
def local_server(profile,overlay=None,bone=False,materials=None,surface=False):
    files,index=server_files(profile,overlay,bone)
    custom={}
    if surface:
        from Field.sa_water_scope import probe
        custom,index=probe(profile,files,index)
    # Fresh browser origins must not materialize multi-GB duplicates of the same read-only IMG files.
    # Retain the supplied loader's in-memory path, leaving its HTTP block and asset selection unchanged.
    loader=files['/loader.js'].read_bytes()
    marker=b'store = (await opfsStore().catch(() => null)) ?? (await idbStore().catch(() => null));'
    if loader.count(marker)!=1:raise RuntimeError('Unknown disk cache switch')
    memory_only=loader.replace(marker,b'store = null;')
    # Optional WebGPU instrumentation runs inside this disposable lab origin only.
    shader=materials.script() if hasattr(materials,'script')else materials
    test_worker=None if not shader else shader+b'\n'+files['/worker.js'].read_bytes()
    class Stream(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def log_message(self,*a):pass
        def do_GET(self):
            if self.headers.get('Host')!=host or self.headers.get('Sec-Fetch-Site')not in ('same-origin','none',None):
                self.send_error(403);return
            path=unquote(urlsplit(self.path).path)
            item=files.get(path)
            body=index if path=='/game-index.json'else memory_only if path=='/loader.js'else test_worker if path=='/worker.js'else custom.get(path)
            if path.startswith('/terrain/') and hasattr(materials,'fetch'):
                body=materials.fetch(path)
            if item is None and body is None:self.send_error(404);return
            n=len(body)if body is not None else item.stat().st_size
            mime='application/octet-stream' if item is None and path.startswith('/terrain/')else 'application/json' if path=='/game-index.json' else {'.wasm':'application/wasm','.js':'text/javascript','.html':'text/html'}.get(item.suffix,'application/octet-stream')
            rng=self.headers.get('Range')
            a,b=0,n-1
            if rng:
                r=re.fullmatch(r'bytes=(\d+)-(\d*)',rng)
                if not r:self.send_error(416);return
                a=int(r[1]);b=min(int(r[2]or b),b)
                if b<a:self.send_error(416);return
            self.send_response(206 if rng else 200)
            for k,v in (('Content-Type',mime),('Content-Length',str(b-a+1)),('Accept-Ranges','bytes'),('Cache-Control','no-store'),
                        ('Cross-Origin-Opener-Policy','same-origin'),('Cross-Origin-Embedder-Policy','require-corp'),
                        ('Cross-Origin-Resource-Policy','same-origin'),('Content-Security-Policy',"connect-src 'self' blob:; frame-ancestors 'none'")):
                self.send_header(k,v)
            if rng:self.send_header('Content-Range',f'bytes {a}-{b}/{n}')
            self.end_headers()
            try:
                if body is not None:self.wfile.write(body[a:b+1]);return
                with item.open('rb') as f:
                    f.seek(a)
                    while a<=b:
                        chunk=f.read(min(1024*1024,b-a+1))
                        if not chunk:break
                        self.wfile.write(chunk);a+=len(chunk)
            except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):pass
    with ThreadingHTTPServer(('127.0.0.1',0),Stream)as http:
        host='127.0.0.1:'+str(http.server_port)
        worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
        try:yield 'http://'+host
        finally:http.shutdown();worker.join(3)

def status(page):
    return page.evaluate('() => {let s=window.saGame?.status||{};return [s.state,s.phase,s.client,s.presents,s.error,s.done,s.inMenu,s.lastBlocked,s.io?.arrived,s.io?.store]}')
@contextmanager
def run(profile='cells',backend='webgpu',observe=None,limit=172,overlay=None,bone=False,menu=None,materials=None,surface=False):
    with local_server(profile,overlay,bone,materials,surface)as url, tempfile.TemporaryDirectory(dir=HOME/'temp',prefix='sa-',ignore_cleanup_errors=True)as local,sync_playwright()as pw:
        ctx=pw.chromium.launch_persistent_context(local,headless=True,viewport=dict(width=1920,height=1080),service_workers='block',
            args=['--enable-gpu','--use-angle=d3d11','--disable-background-networking','--disk-cache-size=16777216','--mute-audio','--disable-gpu-shader-disk-cache','--disable-background-timer-throttling'])
        try:
            page=ctx.pages[0];page.set_default_timeout(12000)
            ctx.route('**/*',lambda r:r.continue_() if r.request.url.startswith((url+'/', 'blob:'+url+'/'))else r.abort())
            page.add_init_script(NO_POINTER_LOCK)
            count=[0]
            def console(m):
                line=m.text
                if 'eye_node 'in line or 'tile_probe' in line: print(line,flush=True)
                if 'eye_light 'in line or 'eye_health 'in line or 'br_observe 'in line or 'br_camera 'in line or 'eye_sample 'in line:
                    if observe:observe(time.perf_counter(),line)
                elif m.type=='error'or any(x in line.lower()for x in ('panicked','trapped','failed:','eye_command','sphere-eye loaded','mod failed','game-profile loaded','unknown import','fatal:')):
                    if count[0]<14:print(line[:195],flush=True)
                    count[0]+=1
            page.on('console',console)
            page.on('pageerror',lambda e:print('js',str(e)[:165],flush=True))
            page.on('response',lambda r:print('missing',urlsplit(r.url).path[:110],r.status,flush=True)if r.status>=400 else None)
            start=time.perf_counter()
            page.goto(url+'/?autostart=1&pointer=off&full=1&backend='+backend+'&cache_mb=64&mods='+MODNAME+(',sphere-eye' if bone else '')+'&strict=1&inworld=0',wait_until='domcontentloaded',timeout=45000)
            checkpoint=-10;last=None;key=-5;sent=set()
            while time.perf_counter()-start<limit:
                page.wait_for_timeout(320)
                s=status(page);t=time.perf_counter()-start
                if s[0]!=last or t-checkpoint>6 or s[4]:
                    print('boot',round(t,1),str(s)[:330],flush=True)
                    last=s[0];checkpoint=t
                if s[4]or s[5]:raise RuntimeError(str(s)[:400])
                if page.evaluate(READY)and (s[3]or 0)>90:break
                if menu and s[0]in (2,4,7) and (s[0]not in sent or t-key>42):
                    sent.add(s[0])
                    page.keyboard.press(menu,delay=85);key=t
            else:raise RuntimeError('Boot timeout')
            if s[2]!=[1920,1080]:raise ValueError(('native video mode',s[2]))
            if s[-1]!='none':raise ValueError(('Persistent cache active',s[-1]))
            yield page
        finally:ctx.close()
def smoke(profile,backend='webgpu'):
    records=[]
    with run(profile,backend,lambda t,line:records.append((t,line)))as page:
        for i,k in enumerate(['','w','']):
            if k:page.keyboard.down(k)
            page.wait_for_timeout(2300)
            if k:page.keyboard.up(k)
            page.locator('#screen').screenshot(path=str(NATIVE/f'{profile}-boot-{i}.jpg'),quality=92)
            print('input',i,status(page),str(records[-2:])[:410],flush=True)
        write(NATIVE/(profile+'-smoke.json'),records)

if __name__=='__main__':smoke(*sys.argv[1:])
