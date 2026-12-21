"""Lightweight offline regressions. Requires the published snapshot, no services."""
from paths_mobile import *
from review import summarize,audit
from catalog import query,label
from seal import guard
import unittest,tempfile,math
class Checks(unittest.TestCase):
 def test_closed_loop_zero(self):
  r=read(HOME/'results/summary-cycle-r01-fog.json')
  self.assertEqual(r['stops'][0],r['stops'][-1])
  self.assertFalse(audit(dict(r,result='arrived',goalErrorM=0))['finished'])
 def test_order(self):
  r=read(HOME/'results/summary-cycle-k01-day.json')
  self.assertTrue(audit(r)['finished'])
  self.assertFalse(audit(dict(r,trace=r['trace'][::-1]))['finished'])
 def test_hold(self):
  with tempfile.TemporaryDirectory(dir=HOME/'temp') as d:
   d=Path(d);p=d/'sample.jpg';p.write_bytes(b'case')
   guard(p,d)
   (d/'.hold').touch()
   self.assertRaises(RuntimeError,guard,p,d)
   self.assertRaises(RuntimeError,guard,p,d/'other')
 def test_inventory(self):
  self.assertEqual(label(Path('cache/sample.webm'))[0],'P1')
  self.assertEqual(label(Path('unknown.blob'))[0],'P1')
  self.assertEqual(label(Path('preview/frame.jpg'))[0],'P4')
  result=query('NAV-20261219-001',priority='P1',phase='decision')
  self.assertTrue(result)
  self.assertEqual(query(result[0][0])[0],result[0])
  self.assertTrue(query('туман больница'))
  self.assertEqual(query('неттакогослованавигация'),[])
 def test_coverage(self):
  data=summarize()
  self.assertEqual(data['methods']['global'][0]['false'],2)
  self.assertEqual(data['methods']['sectors'][0]['correct'],13)
  self.assertEqual(data['methods']['sectors'][1]['correct'],13)
  self.assertEqual(data['methods']['consensus'][0]['false'],1)
  self.assertEqual(data['replay-sectors']['archive']['frames'],61)
 def test_seal(self):
  p=HOME/'results/summary-evidence.json'
  if not p.exists():self.skipTest('Batch not sealed')
  data=read(p)
  for key,sha in data['sources'].items():self.assertEqual(digest(HOME/f'results/summary-{key}.json'),sha)
  self.assertEqual(len(data['captures']),80)
  for area in {r['area'] for r in data['captures']}:
   group=[r for r in data['captures'] if r['area']==area]
   self.assertEqual(len({tuple(r['pos']) for r in group}),5)
   self.assertEqual(len({(tuple(r['pos']),r['yaw']) for r in group if r['id'].startswith('h-')}),1)
  for r in data['captures']:
   for n,h in enumerate(r['hashes']):
    pic=HOME/'temp/matrix'/r['id']/f'{n}.jpg'
    if r['id'] in data['hold']:self.assertEqual(digest(pic),h)
    else:self.assertFalse(pic.exists())
if __name__=='__main__':unittest.main()
