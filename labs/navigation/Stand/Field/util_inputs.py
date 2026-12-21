"""Sealed input tensors. Evaluation labels and target metadata stay outside the reader."""
from Field import *
import cv2
import hashlib
BATCH=RUNS/'departures'

def put(row,packets,load,elapsed,folder=BATCH):
    if not row['id'].isalnum()or folder.resolve()!=folder.absolute():raise ValueError('Invalid sample')
    sig=[hashlib.sha256(data).hexdigest()for data in packets]
    if len(set(sig))!=8 or load['detailRadius']!=960 or load['anisotropy']<8:raise ValueError('Invalid views')
    f=folder/(row['id']+'.npz')
    if f.exists()or f.is_symlink():raise FileExistsError(f)
    np.savez(f,*packets)
    record=dict(id=row['id'],source=row,load=load,seconds=elapsed,hashes=sig,digest=digest(f),size=f.stat().st_size)
    write(f.with_suffix('.json'),record)
    return record
def packets(folder=BATCH,ids=None):
    seen=set()
    for entry in read(folder/'inputs.json'):
        name=entry['id']
        if not name.isalnum()or name in seen:raise ValueError('Invalid input id')
        seen.add(name)
        if ids and name not in ids:continue
        f=folder/(name+'.npz')
        if digest(f)!=entry['digest']:raise ValueError('Camera packet changed')
        with np.load(f)as batch:
            images=[cv2.imdecode(batch[q],1) for q in batch.files]
            if len(images)!=8 or any(im.shape!=(360,640,3)for im in images):raise ValueError('Invalid images')
            yield name,images
