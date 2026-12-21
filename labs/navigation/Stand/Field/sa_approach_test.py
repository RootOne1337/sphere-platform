"""Implausible progress must be verified outside the repeating roadway."""
from unittest import TestCase
from Field.sa_approach import consistent


class SurfaceTiming(TestCase):
    def test_freewheeling_reverse(self):
        for advance in (-.08,.007,.062):
            self.assertFalse(consistent(.207,.034,6.20,False,advance))

    def test_small_timing_difference(self):
        for advance in (.10,.19,.28):
            self.assertTrue(consistent(.207,.034,6.20,False,advance))

    def test_skipped_repeat(self):
        self.assertFalse(consistent(.40,.07,5.7,False,1.10))

    def test_uncertain_slow_and_braking(self):
        self.assertTrue(consistent(.11,.06,2.1,False,.01))
        self.assertTrue(consistent(.37,.08,4.7,True,.15))
