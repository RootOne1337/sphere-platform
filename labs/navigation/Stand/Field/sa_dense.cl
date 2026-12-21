// Input layout per camera: 192 x uchar8 (two residuals per byte) and two uchar16 headers.
// Decode and normalize a small working tile. Only the immutable packed version spans the map.
#pragma OPENCL EXTENSION cl_khr_fp16 : enable
#define N 192
#define H 16
#define L 1568
static inline float reduce16(float16 v){
    float8 a=v.lo+v.hi;
    float4 b=a.lo+a.hi;
    return (b.x+b.z)+(b.y+b.w);
}
static inline float16 sum192(__local float16 *s,float16 x,int j){
    s[j]=x;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=96;k>=3;k/=2){
        if(j<k)s[j]+=s[j+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    float16 r=(s[0]+s[1])+s[2];
    barrier(CLK_LOCAL_MEM_FENCE);
    return r;
}
static inline float16 gauss(__local float16 *s,int j,__constant const float *weights,int reach,int vreach){
    float16 a=s[j]*weights[0];
    for(int k=1;k<=reach;k++)a+=(s[(j+N-k)%N]+s[(j+k)%N])*weights[k];
    float16 b=a*weights[reach+1];
    for(int k=1;k<=vreach;k++){
        float f=weights[reach+1+k];
        for(int r=0;r<H;r++)b[r]+=(a[max(0,r-k)]+a[min(H-1,r+k)])*f;
    }
    return b;
}
static inline float16 mixsig(float16 y,__local float16 *buf,int j,int mode){
    buf[j]=y;
    barrier(CLK_LOCAL_MEM_FENCE);
    float16 x=gauss(buf,j,W0,2,1);
    if(mode==3){
        float16 p=gauss(buf,j,W2,2,1)-gauss(buf,j,W3,6,4);
        barrier(CLK_LOCAL_MEM_FENCE);
        buf[j]=p*p;
        barrier(CLK_LOCAL_MEM_FENCE);
        float16 z=p*rsqrt(gauss(buf,j,W4,6,4)+(float16).000625f);
        barrier(CLK_LOCAL_MEM_FENCE);
        return z;
    }
    barrier(CLK_LOCAL_MEM_FENCE);
    buf[j]=x;
    barrier(CLK_LOCAL_MEM_FENCE);
    float16 dx=buf[(j+1)%N]-buf[(j+N-1)%N];
    float16 dy;
    for(int k=0;k<H;k++){
        dy[k]=(x[min(k+1,H-1)]-x[max(0,k-1)])*(k==0||k==H-1?1.3f:.65f);
    }
    float16 v=dy*rsqrt(dx*dx+dy*dy+(float16).004225f);
    if(mode==2){
        barrier(CLK_LOCAL_MEM_FENCE);
        return v;
    }
    if(mode==4){
        float16 slow=x*W5[0];
        for(int k=1;k<=8;k++)slow+=(buf[(j+N-k)%N]+buf[(j+k)%N])*W5[k];
        barrier(CLK_LOCAL_MEM_FENCE);
        return x-slow;
    }
    float16 slow=x*W1[0];
    for(int k=1;k<=10;k++)slow+=(buf[(j+N-k)%N]+buf[(j+k)%N])*W1[k];
    float16 p=x-slow;
    barrier(CLK_LOCAL_MEM_FENCE);
    buf[j]=p*p;
    barrier(CLK_LOCAL_MEM_FENCE);
    float16 c=p*rsqrt(gauss(buf,j,W4,6,4)+(float16).000625f);
    barrier(CLK_LOCAL_MEM_FENCE);
    if(mode==1)return v+.55f*c-.25f*dx*rsqrt(dx*dx+dy*dy+(float16).004225f);
    return c;
}
__kernel void decode_tile(__global const uchar *src,__global char16 *out,
                          __global float *norm,int first,int mode){
    int j=get_local_id(0),idx=get_group_id(0),i=first+idx;
    __global const uchar *p=src+(size_t)i*L;
    uchar8 z=vload8(j,p);
    float16 a=convert_float16(vload16(0,p+L-32))*(1.f/78.f)+2.4f;
    float16 b=convert_float16(vload16(0,p+L-16))*(1.f/384.f);
    float16 y;
    for(int k=0;k<8;k++){
        int r=z[k]&15, h=z[k]>>4;
        y[2*k]=r==15?4.5643481915f:a[2*k]+b[2*k]*(r-7);
        y[2*k+1]=h==15?4.5643481915f:a[2*k+1]+b[2*k+1]*(h-7);
    }
    __local float16 buf[N];
    float16 signal=mixsig(y,buf,j,mode);
    float16 u=signal-sum192(buf,signal,j)*(1.f/N);
    float16 s=sqrt(fmax((float16)0.f,sum192(buf,u*u,j)*(1.f/N)));
    float16 f=u/(s+(.4f/H)*reduce16(s)+.0001f);
    char16 q=convert_char16_sat_rte(50.f*clamp(f,-2.5f,2.5f));
    out[idx*N+j]=q;
    float16 w=convert_float16(q)/50.f;
    float16 mag=sum192(buf,w*w,j);
    if(!j)norm[i]=rsqrt(reduce16(mag)+100.f);
}
__kernel void turn(__global const char16 *tile,__constant const half16 *ring,
                   __global float *scores,__global uchar *shift,int first){
    int j=get_local_id(0),idx=get_group_id(0),i=first+idx;
    __local half16 ref[384];
    ref[j]=ref[j+N]=convert_half16(tile[idx*N+j])*(half).02h;
    barrier(CLK_LOCAL_MEM_FENCE);
    half16 a=0.h,b=0.h;
    #pragma unroll 4
    for(int k=0;k<N;k+=2){
        a=fma(ref[j+k],ring[k],a);
        b=fma(ref[j+k+1],ring[k+1],b);
    }
    float v=reduce16(convert_float16(a)+convert_float16(b));
    __local float values[N];
    __local uchar pos[N];
    values[j]=v;pos[j]=j;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=96;k>=3;k/=2){
        if(j<k && values[j+k]>values[j]){
            values[j]=values[j+k];pos[j]=pos[j+k];
        }
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    if(!j){
        int winner=values[1]>values[0]?1:0;
        if(values[2]>values[winner])winner=2;
        scores[i]=values[winner];
        shift[i]=pos[winner];
    }
}
