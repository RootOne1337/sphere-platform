// Third-person observer, driven exclusively by committed 30 Hz motion samples.
field.observer = (riding, props={}) => {
  const {T,assets:a,cameraCanvas:screen}=field;
  const {body,coat,head,limbs}=field.makeActor(riding);
  const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z),Z=V(0,0,1),X=V(1,0,0);
  const clamp=(n,lo,hi)=>Math.max(lo,Math.min(hi,n));
  const axis=new T.Quaternion(),vec=V();
  const camera=a.camera;
  camera.fov=riding?45:45;
  camera.updateProjectionMatrix();
  const hemi=a.scene.children.find(x=>x.isHemisphereLight);
  const key=a.scene.children.find(x=>x.isDirectionalLight);
  const amb=new T.HemisphereLight(0xfff8ea,0x8292ae,1.3);
  const rim=new T.DirectionalLight(0xffe6c6,1.5);
  amb.layers.set(3);rim.layers.set(3);
  a.scene.add(amb,rim);camera.layers.enable(3);
  body.traverse(o=>o.layers.enable(3));
  let motor,wheels=[];
  if(riding){
    a.vehicle([0,0,0],Math.PI/2,true);
    const rear=a.scene.getObjectByName('wheel_rear');
    motor=rear;while(motor.parent!==a.scene)motor=motor.parent;
    motor.position.set(0,0,0);motor.rotation.set(0,0,0);
    motor.updateMatrixWorld(true);
    for(const name of ['wheel_rear','wheel_front']){
      const part=motor.getObjectByName(name),parent=part.parent;
      const center=new T.Box3().setFromObject(part).getCenter(V());
      const pivot=new T.Group();
      pivot.position.copy(parent.worldToLocal(center));parent.add(pivot);
      pivot.attach(part);wheels.push(pivot);
    }
    motor.traverse(o=>o.layers.enable(3));
  } else a.vehicle(null);
  function align(o,start,end,len){
    vec.subVectors(end,start);o.scale.z=vec.length()/len;
    o.position.copy(start);
    const z=vec.normalize(),y=V().crossVectors(z,X).normalize(),x=V().crossVectors(y,z);
    o.quaternion.setFromRotationMatrix(new T.Matrix4().makeBasis(x,y,z));
  }
  function joint(a,b,pole,lenA,lenB){
    const d=b.clone().sub(a),l=d.length();
    d.normalize();
    const u=pole.addScaledVector(d,-pole.dot(d)).normalize();
    const at=clamp((l*l+lenA*lenA-lenB*lenB)/(2*l),0,lenA);
    return a.clone().addScaledVector(d,at).addScaledVector(u,Math.sqrt(Math.max(0,lenA*lenA-at*at)));
  }
  const shade=document.createElement('canvas'),s=shade.getContext('2d');
  shade.width=shade.height=256;
  const tex=new T.CanvasTexture(shade);
  tex.generateMipmaps=false;tex.minFilter=T.LinearFilter;
  const shadow=new T.Mesh(new T.PlaneGeometry(6.4,6.4),
    new T.MeshBasicMaterial({map:tex,color:0x151a25,transparent:true,opacity:.65,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-2}));
  shadow.renderOrder=10;a.scene.add(shadow);
  function paint(row,strokes){
    shadow.position.fromArray(row.pos);shadow.position.z+=.021;
    shadow.rotation.set(row.slope,0,row.heading-Math.PI/2,'ZYX');
    const light=key.position.clone().applyAxisAngle(Z,-shadow.rotation.z);
    const lx=-light.x/light.z,ly=-light.y/light.z;
    s.clearRect(0,0,256,256);s.save();s.translate(128,128);s.scale(40,-40);
    s.lineCap='round';s.filter='blur(2px)';
    function line(u,v,w,proj){
      const xy=q=>{
        const local=q.clone().applyAxisAngle(V(0,1,0),-row.roll);
        return [local.x+proj*lx*local.z,local.y+proj*ly*local.z];
      };
      s.beginPath();s.moveTo(...xy(u));s.lineTo(...xy(v));s.lineWidth=w;s.stroke();
    }
    s.strokeStyle='rgba(0,0,0,.29)';
    for(const [u,v,w] of strokes)line(u,v,w,1);
    if(riding){
      line(V(0,-.8,.4),V(0,.84,.45),.4,1);
      s.strokeStyle='rgba(0,0,0,.38)';
      line(V(0,-.71,0),V(0,.71,0),.43,0);
      s.strokeStyle='rgba(0,0,0,.76)';
      for(const sign of [-1,1])line(V(0,sign*.67-.1,0),V(0,sign*.67+.1,0),.19,0);
    }else{
      s.strokeStyle='rgba(0,0,0,.19)';line(V(0,-.14),V(0,.14),.52,0);
      s.filter='blur(1.3px)';
      for(const l of limbs){
        const p=l.foot.position;
        s.strokeStyle='rgba(0,0,0,'+clamp(1-p.z*4,.08,.75)+')';
        line(p.clone().add(V(0,-.05)),p.clone().add(V(0,.14)),.155,0);
      }
    }
    s.restore();tex.needsUpdate=true;
  }
  function draw(row,geometryOnly=false){
    const {pos,heading:h,v,phase:t,turn,steer,slope,roll}=row;
    const gain=clamp(v/1.18,0,1),cycle=Math.sin(t),sway=cycle*gain;
    const orient=h-Math.PI/2;
    body.rotation.set(slope,-roll,orient,'ZYX');body.position.fromArray(pos);
    if(riding){
      a.vehicle(pos,h,true,steer,roll);
      motor.rotation.copy(body.rotation);
      motor.position.copy(body.position).add(V(0,0,a.profile.lift).applyQuaternion(body.quaternion));
      for(const wheel of wheels)wheel.rotation.x=-row.s/.231;
    }
    const ankles=row.feet.map(f=>V(...f).sub(body.position).applyAxisAngle(Z,-orient));
    let hips;
    if(riding){
      hips=V(0,-.341,.899);
      coat.rotation.set(-.413-.027*gain-.09*Math.abs(steer),.29*steer,1.08*steer,'XYZ');
    }else{
      const swing=.038*gain*Math.cos(t);
      let z=.929+.019*gain*Math.cos(2*t);
      const x=-.025*gain*Math.cos(t);
      for(const [j,l] of limbs.entries()){
        const off=ankles[j].clone().sub(V(x+l.sign*.1,-.005-l.sign*swing));
        z=Math.min(z,ankles[j].z+Math.sqrt(Math.max(.45,.885**2-off.x**2-off.y**2)));
      }
      hips=V(x,-.008,z);
      coat.rotation.set(-.025-.084*gain,-.035*Math.cos(t)*gain-.032*turn,.105*sway+.063*turn,'ZXY');
    }
    coat.position.copy(hips);
    head.rotation.set(.055+(riding?.28:0),-.10*roll-.15*steer,.23*turn-coat.rotation.z*.75);
    const torso=q=>q.applyQuaternion(coat.quaternion).add(hips);
    const strokes=[[hips,torso(V(0,0,.47)),.39],[torso(V(0,0,.55)),torso(V(0,0,.75)),.217]];
    let stretch=0;
    for(const [j,l] of limbs.entries()){
      const sign=l.sign;
      const hip=hips.clone().add(V(sign*.102,riding?0:-.038*sign*gain*Math.cos(t),-.002));
      let ankle;
      if(riding){
        const down=sign<0?clamp(1-v*.9,0,1):0;
        ankle=V(sign*(.157+.098*down),.19-.26*down,.31-.219*down);
        l.foot.rotation.set(.015,0,-.067*sign);
      }else{
        const foot=row.feet[j];ankle=ankles[j];
        l.foot.rotation.set(foot[4],0,foot[3]-h,'ZYX');
      }
      l.foot.position.copy(ankle);
      const knee=joint(hip,ankle,V(sign*(riding?.23:.063),1,0),.448,.442);
      align(l.thigh,hip,knee,.448);align(l.shin,knee,ankle,.442);
      stretch=Math.max(stretch,l.thigh.scale.z,l.shin.scale.z);
      const shoulder=torso(V(sign*.211,0,.45));
      let grip;
      if(riding){
        const pivot=V(0,.526,.605);
        const handle=V(sign*.328,.313,1.004).sub(pivot).applyAxisAngle(Z,steer).add(pivot);
        l.hand.rotation.set(.74,sign*.20,steer,'ZXY');
        grip=handle.sub(V(0,.016,-.038).applyQuaternion(l.hand.quaternion));
      }else{
        // Pendulum phase is opposite to the forward excursion of the same leg.
        const theta=.36*sign*sway;
        grip=shoulder.clone().add(V(.048*sign,.083-.512*Math.sin(theta),-.542*Math.cos(theta)));
        l.hand.rotation.set(.22-theta,.03*sign,.09*sign,'ZXY');
      }
      const elbow=joint(shoulder,grip,V(sign*.44,-1,riding?-1.35:-.27),.309,.274);
      align(l.arm,shoulder,elbow,.309);align(l.fore,elbow,grip,.274);l.hand.position.copy(grip);
      stretch=Math.max(stretch,l.arm.scale.z,l.fore.scale.z);
      strokes.push([hip,knee,.174],[knee,ankle,.118],[shoulder,elbow,.154],[elbow,grip,.11]);
    }
    if(geometryOnly)return stretch;
    paint(row,strokes);
    rim.position.copy(body.position).add(V(.8,2.4,1.5).applyQuaternion(body.quaternion));
    rim.target=body;
    const eye=V(...row.camera),dir=V(...row.aim).sub(eye);
    if(!riding)dir.z-=.072;
    a.draw([...row.camera,Math.atan2(dir.y,dir.x),Math.atan2(dir.z,Math.hypot(dir.x,dir.y))]);
    return stretch;
  }
  return {draw,body,limbs,coat,screen,motor};
};
