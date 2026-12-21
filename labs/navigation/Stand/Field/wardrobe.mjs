// An original articulated test mannequin. Local right = +X, forward = +Y, up = +Z.
field.makeActor = (riding=false) => {
  const {T,assets}=field, V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), Z=V(0,0,1);
  function group(parent,pos=[0,0,0]){
    const g=new T.Group(); g.position.fromArray(pos);parent.add(g);return g;
  }
  const body=group(assets.scene), coat=group(body);
  const materials=new Map();
  function color(hex,metalness=.01,roughness=.83){
    const key=[hex,metalness,roughness].join(',');
    if(!materials.has(key))materials.set(key,new T.MeshStandardMaterial({color:hex,metalness,roughness,side:T.DoubleSide}));
    return materials.get(key);
  }
  const teal=color(0x196477), shoulder=color(0x21768a), dark=color(0x162a39), tape=color(0x90d6c6),
        gold=color(0xf39a42), seam=color(0x112330), trouser=color(0x263346), pocket=color(0x324359),
        sole=color(0xd0cebb), black=color(0x12191e), rubber=color(0x212429), boot=color(0x544538),
        leather=color(0x9a6841), skin=color(0xad6745), beard=color(0x392827), hair=color(0x1f1b1b),
        buckle=color(0x8c9395,.7,.33), mint=color(0xb4e3db,.2,.4), bag=color(0x324454),
        nylon=color(0x485760), hood=color(0x12354c), hats=color(0xa84620);
  function put(parent,geometry,mat,pos=[0,0,0],rot=[0,0,0]){
    const m=new T.Mesh(geometry,mat);parent.add(m);m.position.fromArray(pos);m.rotation.set(...rot);return m;
  }
  const sphere=new T.SphereGeometry(1,20,14), boxGeo=new T.BoxGeometry(1,1,1);
  function ball(g,m,where,size,rot){
    const o=put(g,sphere,m,where,rot);o.scale.fromArray(size);return o;
  }
  function box(g,m,where,size,rot){
    const o=put(g,boxGeo,m,where,rot);o.scale.fromArray(size);return o;
  }
  // Loft through anatomically placed sections. Exponent lets textile panels have flatter backs.
  function loft(g,m,sections,exp=1,n=24){
    const v=[],idx=[];
    const curve=x=>Math.sign(x)*Math.pow(Math.abs(x),exp);
    sections.forEach(([z,r,d,y=0,x=0],j)=>{
      for(let i=0;i<n;i++){
        const a=i*Math.PI*2/n;
        v.push(x+r*curve(Math.cos(a)),y+d*curve(Math.sin(a)),z);
        if(j){const b=(j-1)*n+i, c=(j-1)*n+(i+1)%n;idx.push(b,c,b+n,b+n,c,c+n)}
      }
    });
    const h=(sections.length-1)*n;
    for(let i=1;i<n-1;i++)idx.push(0,i+1,i,h,h+i,h+i+1);
    const geo=new T.BufferGeometry();
    geo.setAttribute('position',new T.Float32BufferAttribute(v,3));geo.setIndex(idx);geo.computeVertexNormals();
    return put(g,geo,m);
  }
  function cord(g,m,points,r=.006){
    return put(g,new T.TubeGeometry(new T.CatmullRomCurve3(points.map(q=>V(...q))),Math.max(8,points.length*3),r,7,false),m);
  }
  // Jacket with a double storm flap, gathered hem and high collar.
  loft(coat,dark,[[-.081,.157,.111],[-.046,.18,.127],[.015,.187,.134],[.08,.16,.123]],.82);
  loft(coat,teal,[[-.032,.183,.135],[-.017,.196,.146],[.034,.201,.147],[.056,.192,.15],
    [.10,.183,.142],[.13,.185,.134],[.176,.176,.13],[.225,.178,.133],[.322,.193,.141,.009],
    [.405,.214,.145,.009],[.463,.228,.13],[.512,.202,.108],[.55,.098,.091]],.82);
  loft(coat,shoulder,[[.399,.206,.139,.009],[.437,.225,.143,.003],[.49,.222,.124],[.526,.172,.12],[.558,.097,.083]],.84);
  loft(coat,hood,[[.488,.145,.104],[.54,.129,.117],[.593,.123,.11],[.613,.12,.099]]);
  ball(coat,dark,[0,-.091,.504],[.192,.134,.09],[-.18,0,0]);
  ball(coat,teal,[0,-.099,.528],[.186,.131,.078],[-.18,0,0]);
  cord(coat,dark,[[0,.147,.02],[0,.138,.18],[0,.156,.39],[0,.112,.53]],.009);
  for(const s of [-1,1]){
    cord(coat,seam,[[s*.064,.137,.08],[s*.126,.114,.156],[s*.16,.081,.217]],.006);
    cord(coat,dark,[[s*.105,-.18,.06],[s*.19,-.085,.15],[s*.204,.017,.24],[s*.171,.115,.39],
      [s*.147,.087,.516],[s*.126,-.02,.531],[s*.114,-.143,.424]],.022);
    box(coat,buckle,[s*.167,.116,.371],[.043,.022,.035],[.02,s*.18,0]);
  }
  const head=group(coat,[0,.019,.592]);
  ball(head,skin,[0,0,-.003],[.071,.075,.106]);
  loft(head,skin,[[.038,.052,.059,.046],[.059,.076,.085,.035],[.11,.087,.108,.02],
       [.168,.09,.106,.011],[.215,.079,.094,.006],[.245,.04,.05,-.005]]);
  ball(head,beard,[0,.066,.062],[.074,.067,.042]);
  ball(head,hair,[0,-.045,.154],[.094,.083,.101]);
  ball(head,skin,[0,.126,.112],[.019,.024,.027]);
  for(const s of [-1,1]){
    ball(head,skin,[s*.089,-.005,.111],[.017,.022,.035]);
    ball(head,black,[s*.042,.114,.14],[.012,.006,.007]);
    ball(head,hair,[s*.079,-.027,.158],[.017,.07,.046]);
    box(head,hair,[s*.042,.111,.154],[.043,.011,.008],[0,s*.09,0]);
  }
  if(riding){
    const shell=color(0xff9f3b,.15,.38),visor=color(0x15313e,.49,.17);
    ball(head,black,[0,.014,.134],[.134,.148,.165]);
    loft(head,shell,[[.04,.121,.137],[.075,.136,.152],[.16,.145,.16],
       [.216,.139,.154],[.264,.11,.134],[.30,.067,.079],[.312,.012,.014]],.95);
    ball(head,visor,[0,.113,.139],[.14,.097,.106]);
    loft(head,dark,[[.02,.10,.12,.018],[.043,.133,.154,.034],[.073,.143,.162,.024],[.085,.133,.132,.029]]);
    cord(head,dark,[[0,-.139,.063],[0,-.155,.162],[0,-.128,.261],[0,-.06,.308],[0,.11,.288]],.016);
    for(const s of [-1,1])ball(head,buckle,[s*.141,.012,.146],[.014,.028,.028]);
  }else{
    loft(head,hats,[[.164,.106,.121],[.207,.105,.122],[.249,.097,.112],[.272,.064,.082],[.284,.013,.014]],.92);
    loft(head,color(0xd8652c),[[.155,.104,.119],[.164,.113,.126],[.193,.112,.13],[.203,.107,.124]],.9);
    for(let i=0;i<20;i++){
      const a=i*Math.PI/10;
      cord(head,hats,[[.11*Math.cos(a),.128*Math.sin(a),.164],[.111*Math.cos(a),.128*Math.sin(a),.196]],.0022);
    }
    box(head,dark,[0,-.129,.179],[.04,.007,.024]);
    box(head,sole,[0,-.133,.182],[.024,.003,.004]);
  }
  // Small field pack. Piping, buckles and a paired stripe make the rider easy to follow.
  const pack=group(coat,[0,-.149,.083]);pack.rotation.x=.01;
  loft(pack,seam,[[0,.115,.068],[.028,.153,.09],[.30,.155,.095],[.384,.119,.076],[.402,.083,.06]],.54);
  loft(pack,bag,[[.02,.13,.057,-.06],[.045,.152,.073,-.064],[.27,.152,.079,-.057],
        [.354,.136,.065,-.047],[.385,.097,.05,-.038]],.59);
  loft(pack,nylon,[[.041,.103,.015,-.125],[.054,.129,.031,-.135],[.17,.126,.036,-.129],
                     [.194,.105,.022,-.125]],.53);
  cord(pack,black,[[-.112,-.143,.192],[0,-.167,.174],[.111,-.143,.192]],.006);
  cord(pack,black,[[-.141,-.09,.24],[0,-.138,.231],[.141,-.09,.24]],.005);
  box(pack,black,[0,-.139,.292],[.099,.01,.063]);
  for(let i=-1;i<=1;i++)box(pack,i===1?gold:mint,[i*.021,-.147,.291],[.012,.005,.033],[0,.39,0]);
  for(const s of [-1,1]){
    box(pack,black,[s*.143,-.111,.165],[.022,.026,.186],[.12,0,0]);
    box(pack,buckle,[s*.142,-.122,.185],[.027,.024,.036]);
    box(pack,tape,[s*.077,-.165,.12],[.046,.005,.01]);
    cord(pack,black,[[s*.156,-.06,.04],[s*.165,-.062,.113],[s*.151,-.062,.185]],.012);
    cord(pack,gold,[[s*.135,-.113,.259],[s*.139,-.120,.236],[s*.124,-.142,.207]],.005);
  }
  const limbs=[];
  for(const sign of [-1,1]){
    const thigh=group(body), shin=group(body),foot=group(body),arm=group(body),fore=group(body),hand=group(body);
    loft(thigh,trouser,[[-.04,.087,.091],[.015,.104,.112],[.10,.101,.108],[.23,.084,.093],
                      [.324,.069,.081],[.39,.068,.071],[.429,.063,.071],[.462,.048,.045]],.86);
    ball(thigh,pocket,[sign*.077,.008,.214],[.035,.069,.083]);
    loft(shin,trouser,[[-.026,.061,.071],[.012,.068,.071],[.06,.067,.068],[.12,.069,.077],
                       [.235,.062,.07],[.32,.052,.061],[.35,.055,.062],[.395,.048,.052],[.428,.046,.048]],.87);
    loft(shin,dark,[[.368,.053,.062],[.382,.056,.063],[.419,.048,.055]],.87);
    ball(shin,trouser,[0,0,0],[.067,.073,.07]);
    loft(foot,rubber,[[-.089,.052,.132,.048],[-.08,.06,.147,.047],[-.061,.059,.145,.046]],.64);
    loft(foot,sole,[[-.074,.060,.145,.047],[-.055,.061,.146,.046],[-.048,.06,.14,.044]],.65);
    loft(foot,boot,[[-.05,.058,.143,.044],[-.026,.06,.14,.045],[.003,.055,.109,.019],[.035,.053,.066,-.004],[.065,.047,.061,-.008]],.76);
    ball(foot,leather,[0,.106,-.023],[.056,.082,.022]);
    box(foot,rubber,[0,-.089,-.017],[.081,.016,.06]);
    box(foot,gold,[0,-.099,-.005],[.045,.005,.009]);
    for(let i=0;i<3;i++)box(foot,sole,[0,.051+i*.02,.021-i*.009],[.069,.006,.006]);
    loft(arm,teal,[[-.049,.062,.069],[-.017,.085,.085],[.06,.087,.089],[.16,.074,.078],[.234,.065,.069],[.294,.059,.062],[.327,.049,.051]]);
    loft(arm,shoulder,[[-.054,.05,.058],[-.025,.087,.087],[.034,.092,.093],[.085,.086,.088]]);
    loft(arm,tape,[[.141,.078,.083],[.152,.077,.081]]);
    ball(fore,teal,[0,0,0],[.064,.066,.065]);
    loft(fore,teal,[[0,.062,.061],[.085,.069,.07],[.149,.062,.061],[.199,.054,.06],[.247,.05,.053],[.267,.046,.047]]);
    loft(fore,dark,[[.239,.052,.056],[.246,.056,.055],[.279,.044,.047]]);
    ball(hand,riding?black:skin,[0,.016,-.038],[.041,.053,.069]);
    ball(hand,riding?rubber:skin,[-sign*.029,.044,-.029],[.022,.023,.042]);
    for(let j=0;j<4;j++)ball(hand,riding?black:skin,[0,.055-j*.023,-.082],[.028,.014,.035-.002*j]);
    limbs.push({sign,thigh,shin,foot,arm,fore,hand});
  }
  return {body,coat,head,limbs};
};
