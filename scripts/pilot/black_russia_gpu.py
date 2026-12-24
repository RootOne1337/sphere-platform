"""Optional OpenCL coarse candidate search. No screen capture and no persistent worker.

A group reduces 256 neighbouring candidates to one maximum. Return just
these maxima, never a full cube of position x heading scores to the host.
"""

import numpy as np

from .black_russia_localizer import ANGLE_STEP, PLANE_SIDE, PLANE_STEP, orient

KERNEL = r"""
__kernel void correlate(
    __global const float * restrict field, int pitch, int side, int batch,
    __global const int * restrict offsets,
    __global const float * restrict samples,
    __global const int * restrict lengths,
    __global float * restrict scores,
    __global int * restrict winners) {
    int col=get_global_id(0), idx=get_local_id(0), q=get_group_id(1);
    int tile=q*batch, n=lengths[q];
    __local float cache[256];
    __local int indices[256];
    float val=-1;
    if (col<side*side) {
        int start=(col/side)*pitch+col%side;
        float ab=0.0f,a=0.0f,aa=0.0f;
        for(int i=0;i<n;i++){
            int elem=tile+i;
            float v=field[start+offsets[elem]];
            a+=v;
            aa=fma(v,v,aa);
            ab=fma(v,samples[elem],ab);
        }
        val=ab*rsqrt(max(aa-a*a/(float)n,72.25f*(float)n));
    }
    cache[idx]=val;
    indices[idx]=col;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=128;k>0;k/=2) {
        if(idx<k && cache[idx+k]>cache[idx]){
            cache[idx]=cache[idx+k];
            indices[idx]=indices[idx+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!idx) {
        int out=q*get_num_groups(0)+get_group_id(0);
        scores[out]=cache[0];
        winners[out]=indices[0];
    }
}
"""


class CoarseGPU:
    def __init__(self, plane, device):
        import pyopencl as cl

        if plane.shape != (896, 896) or device.max_work_group_size < 256:
            raise ValueError("Unsupported search plane or device")
        self.ctx = cl.Context([device])
        self.queue = cl.CommandQueue(self.ctx)
        self.pitch = plane.shape[1]
        self.side = self.pitch - PLANE_SIDE + 1
        self.groups = (self.side**2 + 255) // 256
        self.program = cl.Program(self.ctx, KERNEL).build()
        self.kernel = cl.Kernel(self.program, "correlate")
        self.plane = cl.Buffer(
            self.ctx,
            cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
            hostbuf=np.ascontiguousarray(plane - 55, dtype=np.float32),
        )
        self.angles = len(range(0, 360, ANGLE_STEP))
        self.outsize = self.angles * self.groups * 4
        self.values = cl.Buffer(self.ctx, cl.mem_flags.WRITE_ONLY, self.outsize)
        self.offset = cl.Buffer(self.ctx, cl.mem_flags.WRITE_ONLY, self.outsize)

    def search(self, h):
        import pyopencl as cl

        count = self.angles
        batch = PLANE_SIDE * PLANE_SIDE
        offsets = np.zeros((count, batch), np.int32)
        signals = np.zeros((count, batch), np.float32)
        lengths = np.zeros((count,), np.int32)
        angle = []
        for i, (theta, q, mask) in enumerate(orient(h, ANGLE_STEP, PLANE_STEP, PLANE_SIDE)):
            yy, xx = np.nonzero(mask)
            k = len(yy)
            lengths[i] = k
            offsets[i, :k] = yy * self.pitch + xx
            signals[i, :k] = q[yy, xx]
            angle.append(theta)

        def upload(t):
            return cl.Buffer(
                self.ctx, cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR, hostbuf=t
            )

        src = [upload(t) for t in (offsets, signals, lengths)]
        self.kernel(
            self.queue,
            (self.groups * 256, count),
            (256, 1),
            self.plane,
            np.int32(self.pitch),
            np.int32(self.side),
            np.int32(batch),
            *src,
            self.values,
            self.offset,
        )
        scores = np.empty((count, self.groups), np.float32)
        locations = np.empty((count, self.groups), np.int32)
        cl.enqueue_copy(self.queue, scores, self.values, is_blocking=False)
        cl.enqueue_copy(self.queue, locations, self.offset)
        candidates = []
        for i, row in enumerate(scores):
            used = []
            for j in np.argsort(row)[::-1]:
                y, x = divmod(int(locations[i, j]), self.side)
                if any(abs(x - u) <= 6 and abs(y - v) <= 6 for u, v in used):
                    continue
                used.append((x, y))
                candidates.append(
                    [
                        row[j],
                        angle[i],
                        (x + PLANE_SIDE / 2) * PLANE_STEP,
                        (y + PLANE_SIDE / 2) * PLANE_STEP,
                    ]
                )
                if len(used) >= 3:
                    break
        return np.array(sorted(candidates, reverse=True))
