"""Five-point ground contact, empty areas and conservative mixing of cached sources."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
from scipy.sparse import csr_matrix
from Field.sa_walk_static import contact,prepared

class SurfaceTests(unittest.TestCase):
    def test_footprint(self):
        class Mesh:
            def sample(self,x,ray):
                if not (ray[:,:2]==0.).all()or not (ray[:,2]==-1.).all():raise ValueError('Direction')
                steps=np.full(len(x),.7,'f')
                steps[6]=.99    # excessive spread at a single foot
                steps[10:15]=1.06
                steps[18]=np.inf
                return None,steps
        self.assertEqual(list(contact(Mesh(),np.ones((4,3)))),[1,0,0,0])
        self.assertEqual(len(contact(Mesh(),np.empty((0,3)))),0)
    def test_both_endpoints(self):
        graph=SimpleNamespace(weights=csr_matrix(np.ones((4,4))-np.eye(4)))
        old=SimpleNamespace(exists=lambda:False)
        with patch('Field.sa_walk_static.load_or_create',return_value=(np.array([1,0,1,1]),{})),patch('Field.sa_walk_static.original',return_value=old):
            original,solid,info,_=prepared(graph,None)
        self.assertEqual(original.weights.nnz,12)
        self.assertEqual(solid.weights.nnz,6)
        self.assertEqual(info['admitted'],3)
        self.assertEqual(solid.weights.getrow(1).nnz+solid.weights.getcol(1).nnz,0)

if __name__=='__main__':unittest.main()
