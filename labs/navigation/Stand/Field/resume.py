"""Repeat every previously rejected scooter departure under unchanged conditions."""
from Field.separate import warm_drive
from Field.multilight import LightingMap,locate
from Field.trial_set import SETUPS

def run():
    atlas=LightingMap()
    for name,weather,seed in SETUPS:
        if name not in ('outer-north','outer-south','dock-1'):continue
        warm_drive(name,weather,'proof-'+name+'-'+weather,seed=seed,bank=atlas,detector=locate)
if __name__=='__main__':run()
