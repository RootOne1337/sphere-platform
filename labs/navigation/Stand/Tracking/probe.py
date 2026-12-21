from paths_mobile import *
import tempfile,base64
sys.path.insert(0,str(TEMP/'packages'))
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).parent.resolve()
def browse(pw,temp):
 return pw.chromium.launch_persistent_context(temp,headless=True,viewport=dict(width=1480,height=1000),args=['--disable-gpu-shader-disk-cache','--enable-gpu','--use-angle=d3d11','--disable-background-networking','--disk-cache-size=16777216','--disable-background-timer-throttling'])
def scene(page,url):
 page.on('pageerror',lambda e: print(str(e)[:200],flush=True))
 def inject(r):
  response=r.fetch()
  r.fulfill(response=response,body=response.text()+'\nwindow.inspectView=()=>({assets,T,cameraCanvas});')
 page.route('**/stand.mjs*',inject)
 page.goto(url,wait_until='domcontentloaded',timeout=20000)
 page.wait_for_function('window.standReady',timeout=20000)
 page.locator('#area').select_option('park');page.locator('#seed').fill('0')
def preview(page,mode):
 page.locator('#weather').select_option(mode);page.locator('#appearance-preview').click()
 page.wait_for_function('window.appearancePreview',timeout=70000)
 assert page.evaluate('!appearancePreview.error')
def test():
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='probe-',ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   page=ctx.pages[0]
   scene(page,'http://127.0.0.1:8937/?detail=320')
   preview(page,'fog')
   result=page.evaluate("""()=>{
    const {assets:a,T,cameraCanvas:c}=window.inspectView(),s=a.scene,k=a.camera;
    const h=s.children.find(o=>o.isMesh&&o.material.isMeshBasicMaterial&&o.material.map);
    const ray=new T.Raycaster(),out={};
    const round=v=>v.toArray().map(x=>+x.toFixed(2));
    for(const [x,y] of [[420,752],[870,740],[950,773],[650,790],[560,695],[1310,796],[950,650],[1870,1130]]){
      ray.setFromCamera(new T.Vector2(2*x/2941-1,1-2*y/1665),k);
      const hits=ray.intersectObjects(s.children,true);
      out[x+'-'+y]=hits.filter(g=>g.object.visible&&g.distance<k.far&&
        (g.object!==h||g.point.clone().sub(k.position).setZ(0).length()>205)).slice(0,6).map(g=>{
        const m=g.object,p=m.geometry.getAttribute("position");
        return {source:m===h?'horizon.bin':m.isInstancedMesh?'detail':'other',at:round(g.point),distance:+g.distance.toFixed(2),triangle:m===h?[g.face.a,g.face.b,g.face.c].map(i=>round(new T.Vector3().fromBufferAttribute(p,i))):null};
      })
    }
    function render(){a.renderer.render(s,k);return c.toDataURL('image/jpeg',.94).split(',')[1]}
    const before=render();h.visible=false;const after=render();h.visible=true;
    return {hits:out,before,after,eye:round(k.position),far:k.far}
   }""")
   for name in ('before','after'):(ROOT/(name+'.jpg')).write_bytes(base64.b64decode(result.pop(name)))
   print(str(result)[:980]);write(ROOT/'rays.json',result)
  finally:ctx.close()
if __name__=='__main__':test()
