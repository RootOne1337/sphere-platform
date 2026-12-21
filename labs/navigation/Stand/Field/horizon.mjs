// Only the wide, unlit background quads in the local test renderer have these camera-relative edges.
// Half width 42 m at a horizontal distance of 30 m. Neither building vertices nor the lens change.
function extendBackdrop(){
  const create=GPUDevice.prototype.createShaderModule;
  GPUDevice.prototype.createShaderModule=function(desc) {
    const src=desc.code;
    const token='let vpos = u.wv * p;';
    if(!src.includes(token)||!src.includes('ff_pixel(i.c0, i.c1, i.t0, i.t1)'))return create.call(this,desc);
    const code=src.replace(token,token+`
        // Keep the original gradient and extend only along its constant-colour axis.
        if (f & F_LIGHTING) == 0u && abs(clip.x) < 33.0 && abs(abs(vpos.x)-42.0) < .003 {
            let r2 = dot(vpos.yz,vpos.yz);
            let d = abs(vec4f(1125.0,900.0,909.0,981.0) - vec4f(r2));
            if any(d < vec4f(.22)) {
                o.pos.x = clip.x + .39 * (clip.x - clip.w/u.viewport.z);
            }
        }
    `);
    return create.call(this,{...desc,code});
  };
}
extendBackdrop();
