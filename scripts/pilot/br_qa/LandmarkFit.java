package com.sphereplatform.pilot.brqa;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/** North-up, uniform-scale landmark matching. Refuse competing explanations. */
final class LandmarkFit {
    static final class Match {
        final int kind, u, v;
        final double x, y;
        final boolean seed;

        Match(int kind, int u, int v, double x, double y, boolean seed) {
            this.kind = kind;
            this.u = u;
            this.v = v;
            this.x = x;
            this.y = y;
            this.seed = seed;
        }
    }

    static final class Model {
        final int count;
        final double scale, ox, oy, median;

        Model(int n, double s, double x, double y, double err) {
            count = n;
            scale = s;
            ox = x;
            oy = y;
            median = err;
        }
    }

    private static Model refit(Match[] chosen, int n) {
        double x = 0, y = 0, u = 0, v = 0;
        int x0 = 1920, x1 = 0, y0 = 1080, y1 = 0;
        for (Match m : chosen)
            if (m != null) {
                x += m.x;
                y += m.y;
                u += m.u;
                v += m.v;
                x0 = Math.min(x0, m.u);
                x1 = Math.max(x1, m.u);
                y0 = Math.min(y0, m.v);
                y1 = Math.max(y1, m.v);
            }
        if (x1 - x0 < 88 || y1 - y0 < 100) return null;
        x /= n;
        y /= n;
        u /= n;
        v /= n;
        double cov = 0, energy = 0, aa = 0, bb = 0, ab = 0;
        for (Match m : chosen)
            if (m != null) {
                double a = m.u - u, b = m.v - v, c = m.x - x, d = m.y - y;
                cov += a * c + b * d;
                energy += c * c + d * d;
                aa += a * a;
                bb += b * b;
                ab += a * b;
            }
        if (energy < 1 || aa + bb - Math.hypot(aa - bb, 2 * ab) < 2 * 48 * 48) return null;
        double s = cov / energy;
        if (!(s > .12 && s < 6)) return null;
        double ox = u - s * x, oy = v - s * y;
        double[] error = new double[n];
        int i = 0;
        for (Match m : chosen)
            if (m != null) {
                double e = Math.hypot(m.u - ox - s * m.x, m.v - oy - s * m.y);
                if (e > 4.5) return null;
                error[i++] = e;
            }
        Arrays.sort(error);
        double median = (error[n / 2] + error[(n - 1) / 2]) * .5;
        return median <= 2.2 ? new Model(n, s, ox, oy, median) : null;
    }

    static Model resolve(List<Match> matches, int types) {
        if (matches.size() < 5 || matches.size() > 2300 || types < 5 || types > 32) return null;
        List<Match> seeds = new ArrayList<>();
        for (Match m : matches) if (m.seed) seeds.add(m);
        if (seeds.size() < 2 || seeds.size() > 190) return null;
        double[] residual = new double[types];
        Match[] chosen = new Match[types];
        List<Model> models = new ArrayList<>();
        Model best = null;
        int tried = 0;
        for (int i = 0; i < seeds.size(); i++)
            for (int j = 0; j < i; j++) {
                Match p = seeds.get(i), q = seeds.get(j);
                if (p.kind == q.kind) continue;
                double du = p.u - q.u, dv = p.v - q.v, dx = p.x - q.x, dy = p.y - q.y;
                double energy = dx * dx + dy * dy;
                if (du * du + dv * dv < 10000 || energy < 2500) continue;
                double s = (du * dx + dv * dy) / energy;
                if (!(s > .12 && s < 6) || Math.hypot(s * dx - du, s * dy - dv) > 4) continue;
                if (++tried > 1024) return null;
                double ox = p.u - p.x * s, oy = p.v - p.y * s;
                Arrays.fill(residual, 4.9 * 4.9);
                Arrays.fill(chosen, null);
                int n = 0;
                for (Match m : matches) {
                    double a = m.u - ox - s * m.x, b = m.v - oy - s * m.y;
                    double e = a * a + b * b;
                    if (e < residual[m.kind]) {
                        if (chosen[m.kind] == null) n++;
                        chosen[m.kind] = m;
                        residual[m.kind] = e;
                    }
                }
                if (n < 5) continue;
                Model result = refit(chosen, n);
                if (result == null) continue;
                models.add(result);
                if (best == null
                        || n > best.count
                        || (n == best.count && result.median < best.median)) best = result;
            }
        if (best == null) return null;
        for (Model model : models) {
            if (model.count < best.count - 1) continue;
            double ratio = best.scale / model.scale;
            double a = (960 - best.ox) - (960 - model.ox) * ratio;
            double b = (540 - best.oy) - (540 - model.oy) * ratio;
            if (Math.abs(1 / ratio - 1) > .04 || Math.hypot(a, b) > 15) return null;
        }
        return best;
    }
}
