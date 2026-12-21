from probe import *
def views(page,fix,modes):
 if not fix:page.route('**/journey/horizon.bin*',lambda r:r.fulfill(status=200,content_type='application/octet-stream',body=(NET/'journey/horizon.bin').read_bytes()))
 scene(page,'http://127.0.0.1:8937/?detail=320')
 for mode in modes:
  preview(page,mode)
  data=page.evaluate("""()=>{
  const {assets:a,cameraCanvas:c}=window.inspectView(),k=a.camera;
  const pos=k.position.toArray(),yaw=appearancePreview.heading;
  const imgs=[];
  for(let i=0;i<8;i++){
   a.draw([...pos,yaw-i*Math.PI/4,-.035]);imgs.push(c.toDataURL('image/jpeg',.94).split(',')[1]);
  }
  return {pos,yaw,imgs}}""")
  raw=[base64.b64decode(b) for b in data.pop('imgs')]
  (ROOT/(mode+('-fixed' if fix else '-raw')+'.jpg')).write_bytes(raw[0])
  yield mode,raw,data
def capture():
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='ab-',ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   for flag in [False,True]:
    page=ctx.new_page()
    for mode,raw,truth in views(page,flag,['fog','day','night','mobile-slot']):print(flag,mode,truth,flush=True)
    page.close()
  finally:ctx.close()
if __name__=='__main__':capture()
