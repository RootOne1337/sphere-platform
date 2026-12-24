package com.sphereplatform.pilot.brqa;

import java.io.ByteArrayInputStream;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

public final class MapChecks {
    static void require(boolean passed) {
        if (!passed) throw new AssertionError("map geometry mismatch");
    }

    public static void main(String[] args) throws Exception {
        try {
            new MapLocator(new ByteArrayInputStream(new byte[64]));
            throw new AssertionError("bad bank accepted");
        } catch (IOException expected) {
        }
        MapLocator locator;
        try (FileInputStream in = new FileInputStream(args[0])) {
            locator = new MapLocator(in);
        }
        require(locator.locate((y, h, argb) -> java.util.Arrays.fill(argb, 0)) == null);
        require(locator.locate((y, h, argb) -> java.util.Arrays.fill(argb, -1)) == null);
        List<LandmarkFit.Match> data = new ArrayList<>();
        int[][] points = {{15, 25}, {30, 200}, {300, 180}, {400, 0}, {500, 300}, {600, 145}};
        for (int i = 0; i < points.length; i++) {
            int x = points[i][0], y = points[i][1];
            data.add(new LandmarkFit.Match(i, 2 * x + 90, 2 * y + 57, x, y, true));
            if (i < 4) require(LandmarkFit.resolve(data, 6) == null);
        }
        LandmarkFit.Model m = LandmarkFit.resolve(data, 6);
        require(
                m.count == 6
                        && Math.abs(m.scale - 2) < .00001
                        && Math.abs(m.ox - 90) < .00001
                        && Math.abs(m.oy - 57) < .00001);
        for (int i = 0; i < 5; i++) {
            LandmarkFit.Match a = data.get(i);
            data.add(new LandmarkFit.Match(i, a.u, a.v, a.x + 157, a.y + 480, true));
        }
        require(LandmarkFit.resolve(data, 6) == null);
        MapLocator.Estimate p = new MapLocator.Estimate(-1222, 244, 6, .545, 550, 700);
        require(p.agrees(p));
        require(!p.agrees(null));
        require(!p.agrees(new MapLocator.Estimate(-1230, 244, 6, .545, 550, 700)));
        require(!p.agrees(new MapLocator.Estimate(-1222, 244, 6, .545, 559, 700)));
        require(!p.agrees(new MapLocator.Estimate(-1222, 244, 6, .510, 550, 700)));
        require(p.report().equals("-1222.0,244.0"));
    }
}
