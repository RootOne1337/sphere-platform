"""Verify the single-line exterior experiment through the actual local HTTP transport."""
from Field.sa_water_scope import *
from Field.sa_session import local_server,GAME
import unittest
from urllib.request import build_opener,ProxyHandler,Request

class WaterExperiment(unittest.TestCase):
    def test_exact_delta(self):
        src=GAME['range'][0]/RESOURCE
        data=src.read_bytes()
        rows=data.splitlines(keepends=True)
        changed=exterior(src)
        self.assertEqual(changed.splitlines(keepends=True),rows[:ROW-1]+rows[ROW:])
        self.assertEqual(digest(src),BASELINE)
        self.assertEqual(digest(MOBILE/RESOURCE),BASELINE)
        with self.assertRaises(ValueError):exterior(SOURCE/'sa_water_scope.py')
        with self.assertRaises(ValueError):probe('cells',{},b'[]')
    def test_delivery(self):
        src=GAME['range'][0]/RESOURCE
        baseline=src.read_bytes()
        get=build_opener(ProxyHandler({})).open
        for on in (False,True,False):
            expected=exterior(src)if on else baseline
            with local_server('range',surface=on)as url:
                with get(url+'/game-index.json',timeout=6)as f:
                    row,=(e for e in json.load(f)if e['path']==RESOURCE)
                    self.assertEqual(row['size'],len(expected))
                path=url+'/game/'+RESOURCE
                with get(path,timeout=6)as f:self.assertEqual(f.read(),expected)
                with get(Request(path,headers={'Range':'bytes=30900-40100'}),timeout=6)as f:
                    self.assertEqual(f.getcode(),206)
                    self.assertEqual(f.read(),expected[30900:40101])
            self.assertEqual(src.read_bytes(),baseline)

if __name__=='__main__':unittest.main()
