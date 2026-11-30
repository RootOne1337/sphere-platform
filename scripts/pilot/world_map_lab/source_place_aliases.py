"""Check visual inliers against repeated instances in the original placement table."""
import math

import numpy as np
from scipy.spatial.transform import Rotation


class PlaceAliases:
    def __init__(self, path, revision):
        with np.load(path, allow_pickle=False) as data:
            if str(data["revision"]) != revision:
                raise ValueError("placement table and source index revisions differ")
            self.models = data["model"]
            self.positions = data["positions"]
            self.rotations = Rotation.from_quat(data["rotations"])
            self.low, self.high = data["low"], data["high"]
        order = np.argsort(self.models)
        models, offsets = np.unique(self.models[order], return_index=True)
        self.groups = dict(zip(models, np.split(order, offsets[1:]), strict=True))

    def competitor(self, pose, matches, *, hypotheses=None):
        world = matches["world"]
        pixels = matches["pixels"]
        if len(world) < 8:
            return None
        eye = np.asarray(pose["eye"])
        # Conservative bounds include small errors in the reconstructed corner location.
        lower, upper = world.min(0) - .4, world.max(0) + .4
        nearby = np.flatnonzero(((self.high >= lower) & (self.low <= upper)).all(1))
        groups = {}
        _, cells = np.unique((pixels // 64).astype(int), axis=0, return_inverse=True)

        def bitmask(selected):
            return int.from_bytes(np.packbits(selected, bitorder="little").tobytes(), "little")

        cell_masks = [bitmask(cells == cell) for cell in range(int(cells.max()) + 1)]
        all_points = (1 << len(world)) - 1
        for index in nearby:
            siblings = self.groups[self.models[index]]
            if len(siblings) == 1:
                continue
            inside = ((world >= self.low[index] - .4) & (world <= self.high[index] + .4)).all(1)
            if np.count_nonzero(inside) < 2:
                continue
            covered = bitmask(inside)
            other = siblings[siblings != index]
            relative = self.rotations[other] * self.rotations[index].inv()
            eyes = self.positions[other] + relative.apply(eye - self.positions[index])
            far = np.linalg.norm(eyes - eye, axis=1) > 5.
            far_eyes = eyes[far]
            rotations = relative[far]
            keys = np.rint(np.column_stack((far_eyes, rotations.as_rotvec() * 25))).astype(int)
            for i, (other_eye, values) in enumerate(zip(far_eyes, keys.tolist(), strict=True)):
                key = tuple(values)
                previous = groups.get(key, 0)
                combined = previous | covered
                if combined == previous:
                    continue
                groups[key] = combined
                outside = all_points ^ combined
                independent_cells = 0
                if outside.bit_count() >= 8:
                    for cell_mask in cell_masks:
                        if outside & cell_mask:
                            independent_cells += 1
                            if independent_cells == 3:
                                break
                if independent_cells < 3:
                    if hypotheses is not None:
                        yaw, pitch = pose["heading"], pose["pitch"]
                        direction = rotations[i].apply([
                            math.cos(yaw) * math.cos(pitch),
                            math.sin(yaw) * math.cos(pitch),
                            math.sin(pitch),
                        ])
                        hypotheses.extend([dict(pose, copiedFacade=True), dict(pose, eye=other_eye.tolist(),
                            heading=math.atan2(direction[1], direction[0]),
                            pitch=math.atan2(direction[2], math.hypot(*direction[:2])),
                            copiedFacade=True)])
                    return other_eye
        return None
