// Store local contrast and edge direction separately. One station uses 96 x 8 bytes per channel.
#define FN 96
__kernel void fold(__global const char16 *tile,__global uchar8 *bank,__global float *norm,int first){
    int j=get_local_id(0),idx=get_group_id(0);
    int src=idx*N+j*2;
    float16 p=convert_float16(tile[src])+convert_float16(tile[src+1]);
    uchar16 q=convert_uchar16_rte(7.f+clamp(.028f*p,-7.f,7.f));
    uchar8 code=q.even | (q.odd << 4);
    bank[((size_t)idx+first)*FN+j]=code;
    float16 u=convert_float16(q)-7.f;
    __local float z[FN];
    z[j]=reduce16(u*u);
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=48;k>=3;k/=2){
        if(j<k)z[j]+=z[j+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j)norm[first+idx]=rsqrt(z[0]+z[1]+z[2]+392.f);
}
__kernel void rotate_folded(__global const uchar8 *bank,__constant const half16 *ring,
                            __global const float *energy,__global float *scores,__global uchar *shift,int first){
    int j=get_local_id(0),i=first+get_group_id(0);
    __local half16 ref[2*FN];
    uchar8 raw=bank[(size_t)i*FN+j];
    half16 v;
    v.even=convert_half8(raw & (uchar8)15);
    v.odd=convert_half8(raw>>4);
    ref[j]=ref[j+FN]=v-(half)7.f;
    barrier(CLK_LOCAL_MEM_FENCE);
    half16 a=0.h,b=0.h;
    #pragma unroll 4
    for(int k=0;k<FN;k+=2){
        a=fma(ref[j+k],ring[k],a);
        b=fma(ref[j+k+1],ring[k+1],b);
    }
    __local float values[FN];
    __local uchar pos[FN];
    values[j]=reduce16(convert_float16(a)+convert_float16(b));pos[j]=j;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=48;k>=3;k/=2){
        if(j<k&&values[j+k]>values[j]){
            values[j]=values[j+k];pos[j]=pos[j+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        int winner=values[1]>values[0]?1:0;
        if(values[2]>values[winner])winner=2;
        scores[i]=values[winner]*energy[i];
        shift[i]=pos[winner]*2;
    }
}
