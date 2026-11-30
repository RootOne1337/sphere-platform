import cv2
import numpy as np

from scripts.pilot.world_map_lab.stationary_view_pair import agrees


def test_headings_must_match_observed_turn():
    image = np.random.default_rng(812).integers(0, 256, (360,640), dtype=np.uint8)
    camera = np.array([[201.,0,319.5],[0,201.,179.5],[0,0,1.]])
    delta = .15
    rotation = cv2.Rodrigues(np.array([0.,delta,0.]))[0]
    other = cv2.warpPerspective(image, camera @ rotation @ np.linalg.inv(camera), (640,360))
    first = dict(eye=[0,0,1.5],heading=0,pitch=0)
    assert agrees(first,dict(first,heading=delta),image,other,201.)
    assert not agrees(first,dict(first,heading=-delta),image,other,201.)
    assert not agrees(first,dict(first,eye=[4,0,1.5],heading=delta),image,other,201.)
