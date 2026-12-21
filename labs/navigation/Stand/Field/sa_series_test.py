import unittest
from unittest.mock import patch
from Field.sa_series import HOME,read,validate,checked


class Commands(unittest.TestCase):
    def test_examples(self):
        for file in ('coverage-v1.json','demo-v1.json'):
            rows=read(HOME/'missions'/file)
            for raw in rows:
                task=checked(raw)
                self.assertGreaterEqual(len(task['goals']),6)
                self.assertLessEqual(len(task['goals']),11)

    def test_one_point(self):
        task=checked(dict(name='delivery-probe',site=1,go=[[1,2,-3]]))
        self.assertEqual(task['goals'],[[1,2,-3]])

    def test_automatic(self):
        raw=dict(name='delivery-automatic',site=15,go=[[12.,0.,3.]])
        self.assertTrue(checked(dict(raw,mode='auto'))['automatic'])
        self.assertFalse(checked(raw)['automatic'])
        for mode in ('mount','walk','boat','AUTO'):
            with self.assertRaises(ValueError):checked(dict(raw,mode=mode))

    def test_invalid_fixtures(self):
        row=dict(name='delivery-invalid',site=1,go=[[1,2,3]])
        for item in (dict(name='../trial'),dict(site=True),dict(site=50),dict(hour=-2),
                     dict(hour=24),dict(weather=20),dict(registered=True),dict(camera=[1,2,3]),
                     dict(video=1),dict(go=[[float('nan'),2,3]]),dict(go=[]),dict(go=[[1,2]]),dict(go=[[0,0,0]]*33)):
            with self.subTest(item=item):self.assertRaises(ValueError,checked,dict(row,**item))

    def test_no_writes_on_duplicate_request(self):
        row=dict(name='delivery-newjob',site=1,go=[[1,2,3]])
        with patch('Field.sa_series.write')as sink:
            self.assertRaises(ValueError,validate,'test-unwritten',[row,row],True)
            self.assertRaises(ValueError,validate,'test-unwritten',[dict(row,video=True)],False)
            sink.assert_not_called()


if __name__=='__main__':unittest.main()
