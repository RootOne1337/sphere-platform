package com.sphereplatform.pilot.brqa;

import java.awt.image.BufferedImage;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileInputStream;
import javax.imageio.ImageIO;

public final class Replay {
    public static void main(String[] args) throws Exception {
        ScreenBank bank;
        try (BufferedInputStream src = new BufferedInputStream(new FileInputStream(args[0]))) {
            bank = new ScreenBank(src);
        }
        boolean withMap = args.length > 1 && args[1].endsWith(".brm");
        MapLocator locator = null;
        if (withMap) {
            try (BufferedInputStream src = new BufferedInputStream(new FileInputStream(args[1]))) {
                locator = new MapLocator(src);
            }
        }
        int first = withMap ? 2 : 1;
        for (int i = first; i < args.length; i++) {
            BufferedImage img = ImageIO.read(new File(args[i]));
            if (img == null || img.getWidth() != 1920 || img.getHeight() != 1080)
                throw new IllegalArgumentException("Expected 1080p");
            long started = System.nanoTime();
            String state =
                    bank.classify(
                            (x, y, w, h, dst) -> {
                                img.getRGB(x, y, w, h, dst, 0, w);
                                for (int j = 0; j < w * h; j++) {
                                    int c = dst[j];
                                    dst[j] =
                                            ((c >> 16 & 255) * 77
                                                            + (c >> 8 & 255) * 150
                                                            + (c & 255) * 29
                                                            + 128)
                                                    >> 8;
                                }
                            });
            String extra = "";
            if (locator != null && state.equals("map")) {
                MapLocator.Estimate estimate =
                        locator.locate((y, h, argb) -> img.getRGB(0, y, 1920, h, argb, 0, 1920));
                if (estimate != null) extra = " " + estimate.report() + " " + estimate.types;
            }
            System.out.println(
                    (i - first + 1)
                            + " "
                            + state
                            + " "
                            + ((System.nanoTime() - started) / 1000)
                            + extra);
            img.flush();
        }
    }
}
