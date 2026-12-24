package com.sphereplatform.pilot.brqa;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Portable map reader for build 1641. Called only on a verified map frame. Never interprets a HUD,
 * sends input or retains an image when the task ends.
 */
final class MapLocator {
    interface Pixels {
        void rows(int y, int h, int[] argb);
    }

    static final int WIDTH = 1920, HEIGHT = 1080;
    private static final int BLOCK = 24, SIZE = WIDTH * HEIGHT;
    private final Icon[] icons;
    private final byte[] luma = new byte[SIZE], yellow = new byte[SIZE];
    private final int[] rows = new int[WIDTH * BLOCK];
    private final int[] bright = new int[180000], gold = new int[18000];

    private static final class Icon {
        final int radius, side, ax, ay;
        final byte[] reference;
        final double[] x, y;
        final double sum, variance;
        final int[] offsets, values;
        final double sampleSum, sampleVariance;
        final int id;

        Icon(DataInputStream data) throws IOException {
            id = data.readUnsignedShort();
            radius = data.readUnsignedByte();
            int anchor = data.readUnsignedShort(), n = data.readUnsignedShort();
            side = radius * 2;
            if (radius < 11 || radius > 18 || n < 1 || n > 160 || anchor >= side * side)
                throw new IOException("Invalid landmark");
            ax = anchor % side;
            ay = anchor / side;
            reference = new byte[side * side];
            data.readFully(reference);
            int total = 0, squares = 0;
            for (byte b : reference) {
                int v = b & 255;
                total += v;
                squares += v * v;
            }
            sum = total;
            variance = squares - sum * sum / reference.length;
            if (variance < 500 * reference.length || (reference[anchor] & 255) < 145)
                throw new IOException("Not enough contrast");
            int grid = (side - 4) / 4 + 1;
            offsets = new int[grid * grid];
            values = new int[offsets.length];
            int i = 0;
            total = 0;
            squares = 0;
            for (int v = 2; v < side - 1; v += 4)
                for (int u = 2; u < side - 1; u += 4) {
                    int k = reference[v * side + u] & 255;
                    offsets[i] = v * WIDTH + u;
                    values[i++] = k;
                    total += k;
                    squares += k * k;
                }
            sampleSum = total;
            sampleVariance = squares - sampleSum * sampleSum / i;
            if (sampleVariance < 200 * i) throw new IOException("No sample contrast");
            x = new double[n];
            y = new double[n];
            for (int j = 0; j < n; j++) {
                x[j] = data.readFloat();
                y[j] = -data.readFloat();
                if (!(Math.abs(x[j]) < 4000 && Math.abs(y[j]) < 4000))
                    throw new IOException("Out-of-range landmark");
            }
        }

        boolean coarse(byte[] buf, int start) {
            int a = 0, aa = 0, ab = 0, n = offsets.length;
            for (int i = 0; i < n; i++) {
                int p = buf[start + offsets[i]] & 255;
                a += p;
                aa += p * p;
                ab += p * values[i];
            }
            double energy = aa - (double) a * a / n;
            double cov = ab - a * sampleSum / n;
            return energy >= 144 * n && cov > 0 && cov * cov > .56 * .56 * energy * sampleVariance;
        }

        double score(byte[] buf, int start) {
            int a = 0, aa = 0, ab = 0, j = 0;
            for (int v = 0; v < side; v++) {
                int line = start + v * WIDTH;
                for (int u = 0; u < side; u++) {
                    int p = buf[line + u] & 255;
                    a += p;
                    aa += p * p;
                    ab += p * (reference[j++] & 255);
                }
            }
            double energy = aa - (double) a * a / reference.length;
            return energy < 144 * reference.length
                    ? 0
                    : (ab - a * sum / reference.length) / Math.sqrt(energy * variance);
        }
    }

    MapLocator(InputStream stream) throws IOException {
        DataInputStream data = new DataInputStream(stream);
        if (data.readInt() != 0x42524d31) throw new IOException("Bad BRM1 header");
        int count = data.readUnsignedShort();
        if (count < 5 || count > 32) throw new IOException("Bad BRM1 count");
        icons = new Icon[count];
        Set<Integer> ids = new HashSet<>();
        for (int i = 0; i < count; i++) {
            icons[i] = new Icon(data);
            if (!ids.add(icons[i].id)) throw new IOException("Duplicate landmark type");
        }
        if (data.read() != -1) throw new IOException("Unexpected BRM1 tail");
    }

    private int goldCount;

    private int read(Pixels image) {
        goldCount = 0;
        int brightCount = 0;
        Arrays.fill(yellow, (byte) 0);
        for (int y = 0; y < HEIGHT; y += BLOCK) {
            image.rows(y, BLOCK, rows);
            for (int i = 0; i < rows.length; i++) {
                int c = rows[i],
                        r = c >> 16 & 255,
                        g = c >> 8 & 255,
                        b = c & 255,
                        p = y * WIDTH + i;
                int value = (77 * r + 150 * g + 29 * b + 128) >> 8;
                luma[p] = (byte) value;
                if (value >= 145) {
                    if (brightCount == bright.length) return -1;
                    bright[brightCount++] = p;
                }
                if (r > 164
                        && g > 120
                        && r > g
                        && r - b > 85
                        && (g - b) * 30 > (r - b) * 14
                        && (g - b) * 30 < (r - b) * 29
                        && p > WIDTH
                        && p < SIZE - WIDTH - 1
                        && p % WIDTH != 0
                        && p % WIDTH != WIDTH - 1) {
                    if (goldCount == gold.length) return -1;
                    gold[goldCount++] = p;
                    yellow[p] = 1;
                }
            }
        }
        return brightCount;
    }

    // Negative radial skew points to the tip of the notched arrow. Validate
    // colour, component size, fixed scale, skew and penumbra before using it.
    private double[] player() {
        int[] queue = new int[goldCount];
        double[] candidate = null;
        for (int i = 0; i < goldCount; i++) {
            int seed = gold[i];
            if (yellow[seed] == 0) continue;
            int n = 1;
            queue[0] = seed;
            yellow[seed] = 0;
            int x0 = WIDTH, x1 = 0, y0 = HEIGHT, y1 = 0;
            double x = 0, y = 0;
            for (int j = 0; j < n; j++) {
                int p = queue[j], u = p % WIDTH, v = p / WIDTH;
                x += u;
                y += v;
                x0 = Math.min(x0, u);
                x1 = Math.max(x1, u);
                y0 = Math.min(y0, v);
                y1 = Math.max(y1, v);
                for (int row = p - WIDTH; row <= p + WIDTH; row += WIDTH) {
                    for (int t = row - 1; t <= row + 1; t++)
                        if (yellow[t] != 0) {
                            yellow[t] = 0;
                            queue[n++] = t;
                        }
                }
            }
            if (n < 610
                    || n > 770
                    || x0 < 40
                    || x0 > 1870
                    || y0 < 64
                    || y0 > 1020
                    || x1 - x0 < 29
                    || x1 - x0 > 46
                    || y1 - y0 < 28
                    || y1 - y0 > 46) continue;
            x /= n;
            y /= n;
            double sx = 0, sy = 0;
            for (int j = 0; j < n; j++) {
                double dx = queue[j] % WIDTH - x, dy = queue[j] / WIDTH - y, r2 = dx * dx + dy * dy;
                sx -= dx * r2;
                sy -= dy * r2;
            }
            double norm = Math.hypot(sx, sy);
            if (norm / n < 95 || norm / n > 205) continue;
            double dx = sx / norm, dy = sy / norm;
            int rear = 0, sides = 0, tip = 0;
            for (int j = 0; j < n; j++) {
                double u = queue[j] % WIDTH - x, v = queue[j] / WIDTH - y;
                double longitudinal = u * dx + v * dy, across = Math.abs(u * dy - v * dx);
                if (longitudinal < -11 && across < 3) rear++;
                if (longitudinal < -9 && across > 10) sides++;
                if (longitudinal > 16 && across < 5) tip++;
            }
            if (rear > 10 || sides < 15 || tip < 8) continue;
            if (candidate != null) return null;
            candidate = new double[] {x + .5 + 4.3 * dx, y + .5 + 4.3 * dy};
        }
        return candidate;
    }

    Estimate locate(Pixels image) {
        int pixels = read(image);
        if (pixels < 0) return null;
        double[] arrow = player();
        if (arrow == null) return null;
        List<LandmarkFit.Match> hypotheses = new ArrayList<>();
        int count = 0;
        for (int k = 0; k < icons.length; k++) {
            Icon icon = icons[k];
            int n = 0;
            int[] xs = new int[60], ys = new int[60];
            double[] score = new double[60];
            for (int j = 0; j < pixels; j++) {
                int left = bright[j] % WIDTH - icon.ax, top = bright[j] / WIDTH - icon.ay;
                if (left < 0 || top < 0 || left + icon.side > WIDTH || top + icon.side > HEIGHT)
                    continue;
                int start = top * WIDTH + left;
                if (!icon.coarse(luma, start)) continue;
                if (++count > 75000) return null;
                double val = icon.score(luma, start);
                if (val <= .80) continue;
                int m = 0;
                while (m < n && (Math.abs(xs[m] - left) > 6 || Math.abs(ys[m] - top) > 6)) m++;
                if (m == 60) return null;
                if (m == n) n++;
                if (score[m] < val) {
                    xs[m] = left;
                    ys[m] = top;
                    score[m] = val;
                }
            }
            if (hypotheses.size() + n * icon.x.length > 2300) return null;
            for (int j = 0; j < n; j++)
                for (int t = 0; t < icon.x.length; t++)
                    hypotheses.add(
                            new LandmarkFit.Match(
                                    k,
                                    xs[j] + icon.radius,
                                    ys[j] + icon.radius,
                                    icon.x[t],
                                    icon.y[t],
                                    icon.x.length <= 10));
        }
        LandmarkFit.Model model = LandmarkFit.resolve(hypotheses, icons.length);
        if (model == null) return null;
        double wx = (arrow[0] - model.ox) / model.scale, wy = (model.oy - arrow[1]) / model.scale;
        if (Math.abs(wx) > 4000 || Math.abs(wy) > 4000) return null;
        return new Estimate(wx, wy, model.count, model.scale, arrow[0], arrow[1]);
    }

    static final class Estimate {
        final double x, y, scale, u, v;
        final int types;

        Estimate(double x, double y, int types, double scale, double u, double v) {
            this.x = x;
            this.y = y;
            this.types = types;
            this.scale = scale;
            this.u = u;
            this.v = v;
        }

        boolean agrees(Estimate other) {
            return other != null
                    && Math.hypot(x - other.x, y - other.y) <= 4
                    && Math.hypot(u - other.u, v - other.v) <= 3
                    && Math.abs(scale / other.scale - 1) <= .01;
        }

        String report() {
            return String.format(java.util.Locale.ROOT, "%.1f,%.1f", x, y);
        }
    }
}
