package com.sphereplatform.pilot.brqa;

import java.io.BufferedInputStream;
import java.io.FileInputStream;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
import java.io.File;

public final class Replay {
    public static void main(String[] args) throws Exception {
        ScreenBank bank;
        try (BufferedInputStream src=new BufferedInputStream(new FileInputStream(args[0]))) {
            bank=new ScreenBank(src);
        }
        for (int i=1;i<args.length;i++) {
            BufferedImage img=ImageIO.read(new File(args[i]));
            if (img==null || img.getWidth()!=1920 || img.getHeight()!=1080)
                throw new IllegalArgumentException("Expected 1080p");
            long started=System.nanoTime();
            String state=bank.classify((x,y,w,h,dst)->{
                img.getRGB(x,y,w,h,dst,0,w);
                for (int j=0;j<w*h;j++) {
                    int c=dst[j];
                    dst[j]=((c>>16 & 255)*77+(c>>8 & 255)*150+(c & 255)*29+128)>>8;
                }
            });
            System.out.println(i+" "+state+" "+((System.nanoTime()-started)/1000));
            img.flush();
        }
    }
}
