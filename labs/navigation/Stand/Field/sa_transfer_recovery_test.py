"""Loss before boarding must never fall back to a missing landmark file."""
from unittest import TestCase
from unittest.mock import patch,Mock
from types import SimpleNamespace
import numpy as np
from Field import sa_pilot as m
from Field.sa_transfers import FootLink


class MissingBank(TestCase):
    def exercise(self,service):
        page,cam=Mock(),Mock()
        image=np.zeros((90,160,3),'u1')
        cam.get.return_value=(m.time.perf_counter(),image)
        v=SimpleNamespace(fails=5,last=dict(points=0),pos=np.array([0.,0.,1.5]),yaw=.1,pitch=-.24,
                          update=Mock(return_value=False),local_step=Mock(return_value=False),
                          after_turn=Mock(return_value=False),rescue=Mock(return_value=False))
        with patch.object(m,'buttons')as send,patch.object(m.cv2,'imwrite'),patch.object(m.Vision,'start')as old:
            status=m.control(page,cam,v,[[0.,0.],[8.,0.]],1.,m.time.perf_counter(),[],[],None,service)
            self.assertEqual(status,'no fix')
            old.assert_not_called()
            self.assertEqual(send.call_args.args[1],[])
        page.wait_for_timeout.assert_called_with(330)

    def test_no_index(self):
        self.exercise(None)

    def test_scans_then_stops(self):
        s=FootLink()
        s.look=Mock(return_value=None)
        self.exercise(s)
        s.look.assert_called_once()

    def test_independent_legs(self):
        a,b=FootLink(),FootLink()
        a.update(None,2.1,0.,None)
        a.rolls.append(1)
        self.assertEqual((b.map.metres,b.rolls),(0.,[]))
