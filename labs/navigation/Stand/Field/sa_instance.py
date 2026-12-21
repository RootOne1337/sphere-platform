"""One geometry per distinct model. Reuse an in-memory object at every occurrence in the map.
Uses the documented Embree 4 CPU instance and ray API furnished by the installed embreex package.
No geometry or texture cache is written. A tiny two-instance test is mandatory before a large load.
"""
from Field import *
from Field.ray_bank import sc
from Field.surfaces import scene_db
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from numba import njit
import ctypes as ct
import embreex,gzip,psutil
from functools import lru_cache

@lru_cache(maxsize=1)
def runtime():
    p=Path(embreex.__file__).parent.parent/'embreex.libs'/'embree4.dll'
    if not p.is_file():raise RuntimeError('No bundled Embree 4 runtime')
    lib=ct.CDLL(str(p))
    ptr=ct.c_void_p;u=ct.c_uint32;size=ct.c_size_t
    def declare(name,ret,*args):
        f=getattr(lib,'rtc'+name);f.restype=ret;f.argtypes=list(args)
    declare('NewDevice',ptr,ct.c_char_p);declare('ReleaseDevice',None,ptr)
    declare('GetDeviceError',ct.c_int,ptr);declare('GetDeviceProperty',ct.c_ssize_t,ptr,u)
    declare('NewScene',ptr,ptr);declare('ReleaseScene',None,ptr)
    declare('CommitScene',None,ptr);declare('SetSceneFlags',None,ptr,u)
    declare('NewGeometry',ptr,ptr,u);declare('ReleaseGeometry',None,ptr)
    declare('SetNewGeometryBuffer',ptr,ptr,u,u,u,size,size)
    declare('SetGeometryInstancedScene',None,ptr,ptr);declare('SetGeometryTransform',None,ptr,u,u,ptr)
    declare('CommitGeometry',None,ptr);declare('AttachGeometryByID',None,ptr,ptr,u)
    declare('Intersect1',None,ptr,ptr,ptr)
    return lib

class Instances:
    def __init__(self):
        self.api=a=runtime()
        self.device=a.rtcNewDevice(b'threads=6')
        self.root=None
        if not self.device:raise RuntimeError('Cannot create ray tracer')
        self.check()
        if a.rtcGetDeviceProperty(self.device,1)!=4:
            self.close()
            raise RuntimeError('Embree 4 required')
        self.root=self.scene()
    def scene(self):
        q=self.api.rtcNewScene(self.device)
        if not q:raise MemoryError('No scene')
        self.api.rtcSetSceneFlags(q,2)
        return q
    def close(self):
        if self.root:self.api.rtcReleaseScene(self.root);self.root=None
        if self.device:self.api.rtcReleaseDevice(self.device);self.device=None
    def check(self):
        code=self.api.rtcGetDeviceError(self.device)
        if code:raise RuntimeError(f'Embree error {code}')
    def add(self,xyz,faces,poses,first):
        if not (len(poses)and len(faces))or faces.min()<0 or faces.max()>=len(xyz):raise ValueError('Bad triangle list')
        xyz=np.ascontiguousarray(xyz,'f');faces=np.ascontiguousarray(faces,'u4');poses=np.ascontiguousarray(poses,'f')
        if xyz.shape!=(len(xyz),3)or faces.shape!=(len(faces),3)or poses.shape!=(len(poses),3,4):raise ValueError('Buffer shape')
        if not np.isfinite(xyz).all()or not np.isfinite(poses).all():raise ValueError('Non-finite model')
        api=self.api
        template=self.scene()
        try:
            geom=api.rtcNewGeometry(self.device,0)
            if not geom:raise MemoryError('No mesh')
            try:
                for kind,fmt,arr in ((1,0x9003,xyz),(0,0x5003,faces)):
                    dest=api.rtcSetNewGeometryBuffer(geom,kind,0,fmt,12,len(arr))
                    if not dest:raise MemoryError('No buffer')
                    ct.memmove(dest,arr.ctypes.data,arr.nbytes)
                api.rtcCommitGeometry(geom)
                api.rtcAttachGeometryByID(template,geom,0)
            finally:api.rtcReleaseGeometry(geom)
            api.rtcCommitScene(template)
            self.check()
            for j,mat in enumerate(poses):
                inst=api.rtcNewGeometry(self.device,121)
                if not inst:raise MemoryError('No instance')
                try:
                    api.rtcSetGeometryInstancedScene(inst,template)
                    api.rtcSetGeometryTransform(inst,0,0x9134,mat.ctypes.data)
                    api.rtcCommitGeometry(inst)
                    api.rtcAttachGeometryByID(self.root,inst,first+j)
                finally:api.rtcReleaseGeometry(inst)
            self.check()
        finally:api.rtcReleaseScene(template)
    def commit(self):
        self.api.rtcCommitScene(self.root)
        self.check()

@njit(cache=True,nogil=True)
def shoot(intersect,root,origins,rays,ray,hit,depth,texels,sizes,offset,uv,material,start,lamp,axis,sky,out,objects):
    for k in range(len(rays)):
        out[k,:]=sky
        depth[k]=0.
        objects[k]=-1
        skip=np.float32(0.)
        for t in range(6):
            for m in range(3):
                ray[m]=origins[k,m]+skip*rays[k,m];ray[m+4]=rays[k,m]
            ray[3]=0.;ray[7]=0.;ray[8]=160.-skip;hit[9]=-1;hit[10]=0;hit[11]=0
            hit[17]=-1;hit[18]=-1;hit[19]=-1
            intersect(root,ray.ctypes.data,0)
            o=hit[19]
            if o<0 or hit[17]<0 or hit[18]<0:break
            if o>=len(start)-1 or hit[17]>=start[o,1]:raise ValueError('Invalid instance result')
            d=ray[8]+skip
            if d<=.015 or d>160:break
            face=start[o,0]+hit[17]
            mat=material[face]
            u=ray[15];v=ray[16]
            a=uv[face,0,0]+u*(uv[face,1,0]-uv[face,0,0])+v*(uv[face,2,0]-uv[face,0,0])
            b=uv[face,0,1]+u*(uv[face,1,1]-uv[face,0,1])+v*(uv[face,2,1]-uv[face,0,1])
            col=int((a-np.floor(a))*sizes[mat,0]);row=int((b-np.floor(b))*sizes[mat,1])
            entry=offset[mat]+row*sizes[mat,0]+col
            if entry<0 or entry>=len(texels):raise ValueError('Bad texel')
            if texels[entry,3]<125:
                skip=d+np.float32(.025)
                if skip>=160.:break
                continue
            nx=ray[12];ny=ray[13];nz=ray[14]
            nxn=nx*nx+ny*ny+nz*nz
            normal=(nx*lamp[o,0]+ny*lamp[o,1]+nz*lamp[o,2])/math.sqrt(max(nxn,1.e-18))
            if nx*axis[o,0]+ny*axis[o,1]+nz*axis[o,2]<-1.e-8:normal=-normal
            w=np.float32(.75+.23*max(normal,0.))
            depth[k]=d;objects[k]=o
            for m in range(3):out[k,m]=min(255,int(texels[entry,m]*w+.5))
            break

def cast(bank,origins,rays):
    ray=np.zeros(64,'f')
    if ray.ctypes.data%16:raise ValueError('Misaligned scratch ray')
    n=len(rays)
    out=np.empty((n,3),'u1');depth=np.empty(n,'f');objects=np.empty(n,'i4')
    shoot(bank.api.rtcIntersect1,bank.root,origins,rays,ray,ray.view('i4'),depth,bank.texels,bank.sizes,
          bank.offsets,bank.uv,bank.material,bank.start,bank.lamp,bank.axis,sc.SKY,out,objects)
    return out,depth,objects

def verify():
    with closing(Instances()) as a:
        p=np.array([[-2,-1,0],[2,-1,0],[0,2,0]],'f')
        transforms=np.repeat(np.eye(3,4,dtype='f')[None],2,axis=0);transforms[1,:,3]=[6,0,1]
        a.add(p,np.array([[0,1,2]]),transforms,0)
        a.commit()
        a.texels=np.array([[80,160,91,255]],'u1')
        a.sizes=np.array([[1,1]],'i4');a.offsets=np.array([0],'i8')
        a.uv=np.zeros((1,3,2),'f');a.material=np.zeros(1,'u2')
        a.start=np.array([[0,1],[0,1],[1,0]],'i4')
        a.lamp=np.tile(np.array([-.32,.48,.82],'f'),(2,1));a.axis=transforms[:,2,:3].copy()
        xyz=np.array([[0,0,7],[6,0,7],[15,0,7]],'f')
        rays=np.tile(np.array([0,0,-1],'f'),(3,1))
        color,depth,objects=cast(a,xyz,rays)
        if list(objects)!=[0,1,-1]or not np.allclose(depth,[7.,6.,0.])or color[0].tolist()!=[75,150,85]:
            raise RuntimeError((depth,objects,color))
        print('instance interface, two placements and empty ray verified',flush=True)
if __name__=='__main__':verify()
