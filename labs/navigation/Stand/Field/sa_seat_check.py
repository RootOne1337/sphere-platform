"""One stopped night frame and perturbations of its parked location. No driving."""
from Field import *
from Field.sa_shuttle import *
from Field.sa_parking import ground_pose
cv2.setNumThreads(1)
name='delivery-northern'
v=read(NATIVE/f'{name}.json')
line=Arc(v['path']);h=line.heading(0.,2.);q=np.array(line.p[0])
photo=NATIVE/f'{name}-seat.jpg'
observed=cv2.imread(str(photo))
with closing(local(Arc(line.p[:9]),threads=2))as scene:
 answers=[]
 for delta in [0.,1.4,-1.4,4.,-4.]:
  for turn in ([0.,-.7,.7,1.3,-1.3,math.pi] if delta==0. else [0.,math.pi/2.]):
   pos=q+delta*bearing(h)
   r=ground_pose(scene,observed,pos,h+turn)
   answers.append(dict(metres=delta,rotation=scale(turn),match=bool(r),position=r[0].tolist()if r else None,heading=r[1]if r else None))
u=np.array(v['skeleton'])[-1]
for a in answers:
 if a['match']:a['error']=scale(xy(u[13:16],a['position']))
print('seat',len(answers),[a for a in answers if a['match']])
save('sa-seat-height',dict(photo=digest(photo),model=digest(SOURCE/'sa_parking.py'),reference='offline skeleton after decisions',rows=answers,limit='One still image from a known parking place, single-view seeds only. The controller also requires a fresh second image.'))
