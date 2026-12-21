"""G7 ablation. The input is a sweep, without coordinates, scenario names, profiles or landmarks."""
from Field.stereo import Atlas,ColorMap,locate_sweep_3d,locate_3d
from Field.silhouette import alternate
from Field.outfield import open_map,decode
from Field.validation import run
from Field import *
import argparse

class ExteriorMap(ColorMap):
    def prepare(self):
        points,self.buffer=open_map()
        self.original=len(self.eyes)
        self.eyes=np.vstack((self.eyes,points))
        print('extended',len(self.eyes),'map stations',flush=True)
    def fetch(self,used):
        if len(used)==0 or used[0]<0 or used[-1]>=len(self.eyes):raise ValueError('Station not present')
        i=np.searchsorted(used,self.original)
        c,d=super().fetch(used[:i])
        if i==len(used):return c,d
        extra=used[i:]-self.original
        col,z=decode(self.buffer[extra])
        return np.concatenate([c,col]),np.concatenate([d,z])

class Ridge(Atlas):
    # Wider intermediate search. Repetitive scenes can place the correct camera in the
    # low 200s until the third pass over the depth rays has resolved its lateral offset.
    beam=(512,320,160)
    additional=staticmethod(alternate)
class Terrain(Ridge):
    profile=ExteriorMap
    # An additional map raises the number of near-ties before translations are optimized.
    per_channel=260
    beam=(1056,768,384)

def experiment(sets,version,cls=Terrain,selected=False):
    for tag in sets:
        if (RUNS/f'{version}-{tag}.json').exists():raise FileExistsError(version+'-'+tag)
    bank=cls()
    for tag in sets:
        ids=None
        if selected:
            if tag in ('far','real'):raise ValueError('No selective first tests')
            ids=set(read(RESULTS/'summary-blind-g6.json')['cases'][tag]['misses'])
        run(bank,tag,version,ids=ids,search=locate_sweep_3d)
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--name',required=True)
    a.add_argument('--selected',action='store_true')
    a.add_argument('--ridge',action='store_true')
    a.add_argument('sets',nargs='+',choices=['unseen','survey','departures','classic','blind-v2','holdout-v3','retained','real','far'])
    cfg=a.parse_args()
    if not cfg.name.isalnum():raise ValueError('Experiment id should be alphanumeric')
    if 'far'in cfg.sets:raise ValueError('Use the preregistered evaluation runner for a new set')
    experiment(cfg.sets,cfg.name,Ridge if cfg.ridge else Terrain,cfg.selected)
