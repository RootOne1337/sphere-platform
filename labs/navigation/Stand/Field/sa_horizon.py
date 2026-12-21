"""Audit extreme horizontal rays in the stand. Unchanged client, camera, textures and centre projection."""
from Field.sa_wide import *
from Field.sa_transfers import route_with_parking

SCRIPT=SOURCE/'horizon.mjs'

def probe(tag,wide):
    name=f'{tag}-sky-{int(wide)}'
    if not re.fullmatch('[a-z0-9-]+',name)or(NATIVE/(name+'-0.png')).exists():raise FileExistsError(name)
    fixture,_,_=route_with_parking('outer-long',18.,198.)
    setup=preset()[0];setup.update(scenario('transfers',fixture,12,1,traffic_test=True)[0])
    obs=Observer()
    with run('range',overlay=setup,observe=obs,bone=True,materials=Ground(horizon=wide))as page:
        page.keyboard.press('F8',delay=78);page.wait_for_timeout(720)
        cam=Camera(page);cam.get()
        for i in range(3):
            if i:select_lens(page,1)
            page.wait_for_timeout(285)
            _,im=cam.get()
            cv2.imwrite(str(NATIVE/f'{name}-{i}.png'),im)
    return name

def analyse(tag):
    rows=[]
    for i in range(3):
        frames=[cv2.imread(str(NATIVE/f'{tag}-sky-{k}-{i}.png'))for k in range(2)]
        if any(f is None for f in frames):raise ValueError('Incomplete pair')
        a,b=frames;h,w=a.shape[:2]
        edge=int(.083*w)
        diff=np.abs(a.astype(float)-b).mean(axis=-1)
        def signature(image):
            strip=image[:h//3,:edge,:]
            return dict(white=int(np.sum(strip.min(-1)>=245)),mean=scale(strip.mean()),width=edge,
                     dark=int(np.sum(strip.max(-1)<12)))
        rows.append(dict(profile=i,before=signature(a),after=signature(b),
             edgeChange=scale(diff[:h//3,:edge].mean()),centreChange=scale(diff[:,w//4:3*w//4].mean())))
    save('sa-'+tag,dict(rows=rows,patch=digest(SCRIPT),scope='Same fixed course and look direction on separate starts. Sky and clock may advance between frames.'))
    print(rows)
if __name__=='__main__':
    tag=sys.argv[1]
    if not re.fullmatch('[a-z0-9-]+',tag):raise ValueError(tag)
    if '--pair'in sys.argv:
        probe(tag,False)
        probe(tag,True)
    if '--only'in sys.argv:probe(tag,True)
    analyse(tag)
