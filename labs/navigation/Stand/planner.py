from paths_mobile import *
import runpy
args=['serve_world_navmesh','--folder',NET,'--adapter',NET/'journey/ariane-nav.dll','--port','18859','--detail-folder',NET,'--pedestrian-material-overlay',REF/'junction-walkways-v1.bin']
for p in sorted((RUN/'live-preflight/offline-vision-acceptance/surface-routing-20261123/corridor-packs').glob('*.npz')):
 args+=['--pedestrian-corridor',p]
sys.argv=list(map(str,args))
runpy.run_module('scripts.pilot.world_map_lab.serve_world_navmesh',run_name='__main__')
