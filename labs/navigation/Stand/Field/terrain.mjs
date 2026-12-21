// Optional WebGPU material pass inside the isolated test course worker.
// Only a matching BC1 upload can select a source-backed array. No change to a mobile client.
function layerProbe(registry) {
  'use strict';
  if (!globalThis.GPUDevice || !globalThis.GPUTexture) return;
  const layouts = new WeakSet(), owners = new WeakMap(), chosen = new WeakMap();
  const fallback = new WeakMap(), cached = new WeakMap();
  const textureView = GPUTexture.prototype.createView;
  const shader = GPUDevice.prototype.createShaderModule;
  const layout = GPUDevice.prototype.createBindGroupLayout;
  const bind = GPUDevice.prototype.createBindGroup;
  const write = GPUQueue.prototype.writeTexture;
  const probes = new Map(registry.patches.map(s => [s.match, s]));
  const tileSize = registry.metres;
  const table=Uint32Array.from({length:256},(_,i)=>{
    let x=i;
    for(let b=0;b<8;b++)x=x&1?0xedb88320^(x>>>1):x>>>1;
    return x;
  });
  let serial=0;
  function pixels(device,index,t,layer) {
    // All reads are restricted to numbered, manifest-verified material slots on this loopback origin.
    const request=new XMLHttpRequest();
    request.open('GET','/terrain/'+index,false);
    request.responseType='arraybuffer';
    request.send();
    if(request.status!==200 || request.response.byteLength!==1398100) throw Error('Terrain mip count');
    const data=new Uint8Array(request.response);
    let offset=0;
    for(let level=0;level<10;level++) {
      const extent=512>>level;
      write.call(device.queue,{texture:t,mipLevel:level,origin:[0,0,layer]},data,
        {offset,bytesPerRow:extent*4,rowsPerImage:extent},[extent,extent,1]);
      offset+=extent*extent*4;
    }
  }
  function params(device,hit) {
    const b=device.createBuffer({size:48,usage:GPUBufferUsage.UNIFORM|GPUBufferUsage.COPY_DST});
    const arr=new ArrayBuffer(48);
    if(hit){
      new Int32Array(arr).set(hit.choice);
      new Float32Array(arr).set(hit.repeat,4);
      new Float32Array(arr)[8]=1;
    }
    device.queue.writeBuffer(b,0,arr);
    return {buffer:b};
  }
  function atlas(device,size,layers) {
    return device.createTexture({
      label:'Field terrain',format:'rgba8unorm',size:[size,size,layers],
      mipLevelCount:size===512?10:1,usage:GPUTextureUsage.COPY_DST|GPUTextureUsage.TEXTURE_BINDING
    });
  }
  function views(device,texture,hit) {
    if(hit && cached.has(texture))return cached.get(texture);
    if(!fallback.has(device)){
      const flat=atlas(device,1,1);
      const empty={mask:textureView.call(flat),base:textureView.call(flat,{dimension:'2d-array'}),info:params(device,null)};
      fallback.set(device,{empty});
    }
    const group=fallback.get(device);
    if(!hit)return group.empty;
    if(!group.base){
      const array=atlas(device,512,registry.palette);
      for(let j=0;j<registry.palette;j++)pixels(device,j,array,j);
      group.base=textureView.call(array,{dimension:'2d-array'});
    }
    const local=atlas(device,512,1);
    pixels(device,hit.mask,local,0);
    const bound={mask:textureView.call(local),base:group.base,info:params(device,hit)};
    cached.set(texture,bound);
    if(serial++<5)console.log('tile_probe active '+hit.name);
    return bound;
  }
  GPUTexture.prototype.createView=function(opt) {
    const view=textureView.call(this,opt);
    owners.set(view,this);
    return view;
  };
  GPUQueue.prototype.writeTexture=function(dst,data,layout,size) {
    const t=dst.texture;
    if (!dst.mipLevel && t.width===512 && t.height===512 && t.format==='bc1-rgba-unorm') {
      const n=Number(layout.offset||0), ptr=(data.byteOffset||0)+n;
      if(data.byteLength-n>=131072) {
        const bytes=new Uint8Array(data.buffer||data,ptr,131072);
        let c=0xffffffff;
        for(let i=0;i<bytes.length;i++)c=(c>>>8)^table[(c^bytes[i])&255];
        const key=(c^0xffffffff)>>>0;
        const match=probes.get(key);
        if(match!==chosen.get(t))cached.delete(t);
        if(match)chosen.set(t,match);
        else chosen.delete(t);
      }
    }
    return write.call(this,dst,data,layout,size);
  };
  GPUDevice.prototype.createBindGroupLayout=function(desc) {
    if (desc.label!=='d3d9 textures' || desc.entries.length!==4) return layout.call(this,desc);
    const l=layout.call(this,{...desc,entries:[...desc.entries,
       {binding:4,visibility:GPUShaderStage.FRAGMENT,texture:{viewDimension:'2d',sampleType:'float'}},
       {binding:5,visibility:GPUShaderStage.FRAGMENT,texture:{viewDimension:'2d-array',sampleType:'float'}},
       {binding:6,visibility:GPUShaderStage.FRAGMENT,buffer:{type:'uniform',minBindingSize:48}}]});
    layouts.add(l);
    return l;
  };
  GPUDevice.prototype.createBindGroup=function(desc) {
    if(!layouts.has(desc.layout)) return bind.call(this,desc);
    const texture=owners.get(desc.entries.find(e=>e.binding===0).resource);
    const hit=chosen.get(texture);
    const v=views(this,texture,hit);
    return bind.call(this,{...desc,entries:[...desc.entries,{binding:4,resource:v.mask},
       {binding:5,resource:v.base},{binding:6,resource:v.info}]});
  };
  GPUDevice.prototype.createShaderModule=function(desc) {
    let code=desc.code;
    const sample='let tx0 = textureSample(tex0, smp0, uv0);';
    if(!code.includes(sample)||!code.includes('ff_pixel(i.c0, i.c1, i.t0, i.t1)'))return shader.call(this,desc);
    const replace=(old,updated)=>{
      if(!code.includes(old))throw Error('Different lab material layout');
      code=code.replace(old,updated);
    };
    replace('struct VOut {','struct VOut { @location(5) tileXY: vec2f,');
    replace('o.c0 = c0;','o.tileXY = (u.world * vec4f(a.pos.xyz, 1.0)).xy; o.c0 = c0;');
    replace('ff_pixel(i.c0, i.c1, i.t0, i.t1)','ff_pixel(i.c0, i.c1, i.t0, i.t1, i.tileXY)');
    replace('fn ff_pixel(c0: vec4f, c1: vec4f, t0: vec2f, t1: vec2f)',
       '@group(1) @binding(4) var fieldMask: texture_2d<f32>; @group(1) @binding(5) var fieldTiles: texture_2d_array<f32>; struct GroundInfo { ids: vec4i, density: vec4f, flags: vec4f, }; @group(1) @binding(6) var<uniform> ground: GroundInfo;\nfn ff_pixel(c0: vec4f, c1: vec4f, t0: vec2f, t1: vec2f, worldXY: vec2f)');
    replace(sample,`
    var tx0 = textureSample(tex0, smp0, uv0);
    let st = worldXY / ${Number(tileSize).toFixed(4)};
    let dx = dpdx(st);
    let dy = dpdy(st);
    let mx = dpdx(uv0);
    let my = dpdy(uv0);
    if ground.flags.x > 0.5 {
        let mask = textureSampleGrad(fieldMask, smp0, fract(uv0), mx, my).rgb;
        let w = vec4f(mask, max(0.0, 1.0-dot(mask,vec3f(1.0))));
        var rgb = vec3f(0.0);
        var mass = 0.0;
        for(var layer=0; layer<4; layer++) {
            let channel=ground.ids[layer];
            if channel>=0 && w[layer]>0.0 {
                let k = ground.density[layer];
                let result = textureSampleGrad(fieldTiles,smp0,fract(st*k),channel,dx*k,dy*k);
                rgb+=result.rgb*w[layer];
                mass+=w[layer];
            }
        }
        if mass>0.0001 { tx0=vec4f(rgb/mass,tx0.a); }
    }`);
    return shader.call(this,{...desc,code});
  };
}
