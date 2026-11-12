"""Build reference drives from the solo viewer's versioned traffic road graph."""

import hashlib
import heapq
import struct

import numpy as np

ROAD_GRAPH_SHA256 = '3e5bee197f05a4c2335889c1d065c9a5a9123b0b95d9224174da29471cdf7839'


class RoadGraph:
    def __init__(self, path):
        if not 32 <= path.stat().st_size <= 8 * 1024**2:
            raise ValueError('Unexpected road graph size')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != ROAD_GRAPH_SHA256:
            raise ValueError('Road graph differs from the inspected viewer asset')
        magic, version, nodes, links, navs = struct.unpack_from('<4s4I', raw)
        if magic != b'SDRD' or version != 1:
            raise ValueError('Unsupported road graph format')
        offset = 32

        def section(dtype, count):
            nonlocal offset
            values = np.frombuffer(raw, dtype, count, offset)
            offset = (offset + values.nbytes + 3) & ~3
            return values

        self.xyz = section('<i2', 3 * nodes).reshape(-1, 3) / 8
        self.first = section('<u4', nodes + 1)
        section('<u4', nodes)  # Node speed/traffic attributes.
        section('u1', nodes)
        self.to = section('<u4', links)
        self.nav = section('<u4', links)
        self.midpoints = section('<i2', 2 * navs).reshape(-1, 2) / 8
        self.nav_destination = section('<u4', navs)
        self.tangent = section('i1', 2 * navs).reshape(-1, 2) / 100
        self.flags = section('<u4', navs)
        if offset != len(raw):
            raise ValueError('Road graph sections do not exhaust the inspected asset')

    def lane(self, edge):
        nav = self.nav[edge]
        forward = self.to[edge] == self.nav_destination[nav]
        flags = int(self.flags[nav])
        left, right = (flags >> 8) & 7, (flags >> 11) & 7
        if (left if forward else right) == 0 and left != right:
            return None
        tangent = self.tangent[nav] * (1 if forward else -1)
        offset = 5.4 * (.5 - right / 2 if left == 0 else
                        .5 - left / 2 if right == 0 else .5) + ((flags & 255) / 16 if left and right else 0)
        if left and right and (flags & 255) == 0:
            # The narrow, undivided streets give the scooter less clearance
            # from the curb than the traffic simulation's nominal lane center.
            offset *= .35
        return self.midpoints[nav] + offset * tangent[::-1] * [1, -1], tangent

    def path(self, start, end):
        frontier = [(0., start)]
        distance = {start: 0.}
        previous = {}
        while frontier:
            cost, node = heapq.heappop(frontier)
            if cost != distance[node]:
                continue
            if node == end:
                break
            for edge in range(self.first[node], self.first[node + 1]):
                dest = int(self.to[edge])
                if self.lane(edge) is None:
                    continue
                length = float(np.linalg.norm(self.xyz[node] - self.xyz[dest]))
                if cost + length < distance.get(dest, float('inf')):
                    distance[dest] = cost + length
                    previous[dest] = node, edge
                    heapq.heappush(frontier, (cost + length, dest))
        if end not in distance:
            raise ValueError('Road waypoints have no directed connection')
        edges = []
        node = end
        while node != start:
            node, edge = previous[node]
            edges.append(edge)
        return edges[::-1]

    def samples(self, edges):
        lanes = [self.lane(edge) for edge in edges]
        if len(lanes) < 2 or any(lane is None for lane in lanes):
            raise ValueError('Reference requires at least two connected, directed lanes')
        points = [lanes[0][0]]
        for (start, forward), (end, onward) in zip(lanes, lanes[1:]):
            # Cubic Hermite connects the direction of the two lane midpoints.
            distance = float(np.linalg.norm(end - start))
            for t in np.linspace(0, 1, max(3, int(distance / 2) + 2))[1:]:
                points.append((2*t**3 - 3*t**2 + 1)*start + (-2*t**3 + 3*t**2)*end
                              + distance*((t**3 - 2*t**2 + t)*forward + (t**3 - t**2)*onward))
        return np.asarray(points)

    def through(self, checkpoints):
        if (not 2 <= len(checkpoints) <= 16
                or any(type(node) is not int or not 0 <= node < len(self.xyz) for node in checkpoints)
                or any(start == end for start, end in zip(checkpoints, checkpoints[1:]))):
            raise ValueError('Use 2–16 valid road node IDs without adjacent duplicates')
        edges = [edge for start, end in zip(checkpoints, checkpoints[1:]) for edge in self.path(start, end)]
        nodes = [checkpoints[0], *(int(self.to[edge]) for edge in edges)]
        if any(start == end for start, end in zip(nodes, nodes[2:])):
            raise ValueError('The road plan contains an immediate reversal')
        return self.samples(edges), nodes

    def east_beach(self):
        # Begin on the stadium access road, then loop around East Beach without
        # turning back along that access road on subsequent laps.
        approach = self.path(4863, 4886)
        ring = self.path(4886, 5170) + self.path(5170, 5390) + self.path(5390, 4886)
        edges = approach + ring * 5
        nodes = [4863, *(int(self.to[edge]) for edge in edges)]
        if any(a == c for a, c in zip(nodes, nodes[2:])):
            raise ValueError('The reference drive contains a road reversal')
        return self.samples(edges), nodes

    def east_coast_highway(self):
        # Stay on the northbound coast road through East Beach and the
        # bridge. The extra continuation gives the timed capture room to run.
        checkpoints = (5032, 5076, 5098, 10159, 10150, 10145, 10135, 14855,
                       14892, 14865, 18761, 18770, 18779, 18908)
        edges = [edge for start, finish in zip(checkpoints, checkpoints[1:]) for edge in self.path(start, finish)]
        nodes = [checkpoints[0], *(int(self.to[edge]) for edge in edges)]
        if any(first == last for first, last in zip(nodes, nodes[2:])):
            raise ValueError('The coastal reference contains a road reversal')
        return self.samples(edges), nodes
