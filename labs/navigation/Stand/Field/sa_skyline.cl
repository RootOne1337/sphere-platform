// Eight bands around the horizon. Keep magnitude so an edge may switch polarity.
#pragma OPENCL EXTENSION cl_khr_fp16 : enable
#define AZ 192
#define COLS 96
#define STEP 1568
inline float reduce8(float8 v){
    float4 a=v.lo+v.hi;
    return a.x+a.y+a.z+a.w;
}
inline float8 sum8(__local float8 *a,int j,float8 v){
    a[j]=v;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=COLS;k>=3;k/=2){
        if(j<k)a[j]+=a[j+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    float8 result=a[0]+a[1]+a[2];
    barrier(CLK_LOCAL_MEM_FENCE);
    return result;
}
__kernel void encode_sky(__global const uchar *tile,__global uchar4 *atlas,__global float *norm,int first){
    int j=get_local_id(0),idx=get_group_id(0);
    __global const uchar *p=tile+(size_t)idx*STEP;
    uchar4 z=vload4(j*2,p);
    float8 c=convert_float8(vload8(0,p+STEP-32))*(1.f/78.f)+2.4f;
    float8 a=convert_float8(vload8(0,p+STEP-16))*(1.f/384.f);
    float8 y;
    for(int k=0;k<4;k++){
        int r=z[k]&15, h=z[k]>>4;
        // A fixed response for missing rays, independent of observed lighting.
        y[2*k]=r==15?5.84932478f:c[2*k]+a[2*k]*(r-7);
        y[2*k+1]=h==15?5.84932478f:c[2*k+1]+a[2*k+1]*(h-7);
    }
    __local float8 buf[AZ];
    buf[j]=y;
    barrier(CLK_LOCAL_MEM_FENCE);
    float8 dx=(buf[(j+1)%AZ]-buf[(j+AZ-1)%AZ])*.723070823f
              +(buf[(j+2)%AZ]-buf[(j+AZ-2)%AZ])*.138464588f;
    float8 strength=sqrt(dx*dx+.00004f);
    barrier(CLK_LOCAL_MEM_FENCE);
    float8 mean=sum8(buf,j,strength)*(1.f/AZ);
    float8 second=sum8(buf,j,strength*strength)*(1.f/AZ);
    float8 value=(strength-mean)*rsqrt(fmax(second-mean*mean,0.f)+(.005f*reduce8(second)+.001f));
    buf[j]=value;
    barrier(CLK_LOCAL_MEM_FENCE);
    float8 mag=0.f;
    if(j<COLS){
        float8 pair=buf[j*2]+buf[j*2+1];
        uchar8 q=convert_uchar8_rte(7.f+clamp(pair*1.25f,-7.f,7.f));
        atlas[((size_t)first+idx)*COLS+j]=q.even | (q.odd<<4);
        float8 b=convert_float8(q)-7.f;mag=b*b;
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    float8 energy=sum8(buf,j,mag);
    if(!j)norm[first+idx]=rsqrt(reduce8(energy)+93.75f);
}

__kernel void vote_sky(__global const uchar4 *atlas,__constant const half8 *ring,__global const float *norm,
                   __global float *scores,__global uchar *shift,int first){
    int j=get_local_id(0),i=first+get_group_id(0);
    __local half8 cols[COLS*2];
    uchar4 v=atlas[(size_t)i*COLS+j];
    half8 t;
    t.even=convert_half4(v&(uchar4)15);
    t.odd=convert_half4(v>>4);
    cols[j]=cols[j+COLS]=t-7.h;
    barrier(CLK_LOCAL_MEM_FENCE);
    half8 a=0.h,b=0.h;
    #pragma unroll 4
    for(int k=0;k<COLS;k+=2){
        a=fma(cols[j+k],ring[k],a);
        b=fma(cols[j+k+1],ring[k+1],b);
    }
    __local float values[COLS];
    __local uchar pos[COLS];
    values[j]=reduce8(convert_float8(a)+convert_float8(b));pos[j]=j;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=COLS/2;k>=3;k/=2){
        if(j<k&&values[j+k]>values[j]){
            values[j]=values[j+k];pos[j]=pos[j+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        int winner=values[1]>values[0]?1:0;
        if(values[2]>values[winner])winner=2;
        scores[i]=values[winner]*norm[i];
        shift[i]=pos[winner]*2;
    }
}
