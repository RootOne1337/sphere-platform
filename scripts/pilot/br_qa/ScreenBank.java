package com.sphereplatform.pilot.brqa;

import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashSet;
import java.util.Set;

/** Pure Java matcher shared by the device observer and the host replay suite.
 * No recording, thread, IPC, remote input, device APIs or file output.
 */
final class ScreenBank {
    interface Luma {
        void read(int x, int y, int w, int h, int[] dest);
    }

    private static final int PAD = 8;
    private static final class Test {
        final String state;
        final Crop[] crops;
        final double minimum;

        Test(DataInputStream data) throws IOException {
            state = data.readUTF();
            int count = data.readUnsignedByte();
            if (!state.matches("[a-z_0-9]{2,40}") || count < 2 || count > 10)
                throw new IOException("Unexpected template");
            crops = new Crop[count];
            for (int i=0; i<count; i++) crops[i] = new Crop(data);
            minimum = state.equals("disconnected_banner") ? .78 :
                (state.endsWith("_notice") || state.equals("world_hud") ||
                 state.equals("tutorial_visible") || state.equals("guest_lobby") ||
                 state.equals("event_center")) ? .80 : .865;
        }

        boolean matches(Luma frame, int[] scratch, int offset) {
            for (Crop c : crops) if (!c.matches(frame,scratch,offset,minimum)) return false;
            return true;
        }
    }

    private static final class Crop {
        final int x, y, w, h, stride;
        final byte[] template;
        final double sum, variance;
        final int[] indices;

        Crop(DataInputStream data) throws IOException {
            x=data.readUnsignedShort();
            y=data.readUnsignedShort();
            w=data.readUnsignedShort();
            h=data.readUnsignedShort();
            stride=data.readUnsignedByte();
            if (stride<1 || x<PAD || y<PAD || w<1 || h<1 ||
                x+w+PAD>1920 || y+h+PAD>1080 || pixels()>180000)
                throw new IOException("Invalid ROI");
            int n=((w+stride-1)/stride)*((h+stride-1)/stride);
            if (n<48 || n>1550) throw new IOException("Bad sample grid");
            indices=new int[n];
            template=new byte[n];
            data.readFully(template);
            long total=0, energy=0;
            int k=0;
            for (int v=0; v<h; v+=stride) for (int u=0; u<w; u+=stride) {
                indices[k]=v*(w+PAD*2)+u;
                int a=template[k++] & 255;
                total+=a;
                energy+=a*a;
            }
            sum=total;
            variance=energy-sum*sum/n;
            if (variance<16*n) throw new IOException("No template contrast");
        }

        int pixels() { return (w+2*PAD)*(h+2*PAD); }

        boolean matches(Luma frame,int[] buf,int offset,double minimum) {
            int top=y-PAD+offset;
            if (top<0 || top+h+2*PAD>1080) return false;
            frame.read(x-PAD,top,w+2*PAD,h+2*PAD,buf);
            int center=PAD*(w+2*PAD)+PAD;
            // Most matches have the same geometry. Check zero displacement first.
            if (score(buf,center)>=minimum) return true;
            int radius = ((x==147 && y==258) || (x==458 && y==672) ||
                          (x==579 && y==257) || (x==885 && y==670)) ? 8 : 4;
            for (int dv=-radius; dv<=radius; dv++) for (int du=-radius; du<=radius; du++) {
                if ((du!=0 || dv!=0) && score(buf,center+dv*(w+2*PAD)+du)>=minimum) return true;
            }
            return false;
        }

        double score(int[] buf,int start) {
            int n=indices.length;
            long a=0,aa=0,ab=0;
            for (int i=0; i<n; i++) {
                int p=buf[start+indices[i]];
                a+=p;
                aa+=p*p;
                ab+=p*(template[i]&255);
            }
            double energy=aa-(double)a*a/n;
            return energy<9*n ? 0 : (ab-a*sum/n)/Math.sqrt(energy*variance);
        }
    }

    private final Test[] tests;
    private final int[] scratch;

    ScreenBank(InputStream source) throws IOException {
        DataInputStream data=new DataInputStream(source);
        if (data.readInt()!=0x42525631) throw new IOException("Invalid BRV1 bank");
        int count=data.readUnsignedShort();
        if (count<1 || count>128) throw new IOException("Invalid BRV1 count");
        tests=new Test[count];
        int size=1080;
        Set<String> seen=new HashSet<>();
        for(int i=0; i<count; i++) {
            Test t=new Test(data);
            tests[i]=t;
            if (!seen.add(t.state)) throw new IOException("Duplicate state");
            for (Crop c : t.crops) size=Math.max(size,c.pixels());
        }
        if(data.read()!=-1) throw new IOException("Unexpected BRV1 tail");
        scratch=new int[size];
    }

    private boolean dim(Luma frame) {
        long a=0,b=0,dark=0,count=0;
        for (int y=310; y<920; y+=23) {
            frame.read(350,y,1080,1,scratch);
            for (int x=0; x<1080; x+=9) {
                int v=scratch[x];
                a+=v; b+=v*v; count++;
                if (v<10) dark++;
            }
        }
        return dark*4>count*3 || b-(double)a*a/count < 289*count;
    }

    String classify(Luma frame) {
        Set<String> hits=new HashSet<>();
        for (Test t : tests) {
            if (t.state.equals("disconnected_banner")) {
                for (int i=-5; i<=1; i++)
                    if (t.matches(frame,scratch,i*33)) return "disconnected_banner";
            } else if (t.matches(frame,scratch,0)) hits.add(t.state);
        }
        if (hits.contains("keyboard")) return "keyboard";
        if (hits.contains("spawn_station") || hits.contains("spawn_last"))
            hits.remove("spawn_pending");
        if (hits.contains("map_guide")) {
            hits.remove("map"); hits.remove("map_legend");
        }
        boolean guide=false, modal=false;
        for (String id : hits) {
            guide |= id.startsWith("phone_guide_");
            modal |= id.startsWith("gps") || id.equals("menu") || id.equals("statistics")
                || id.equals("chat_settings") || id.startsWith("command");
        }
        if (guide) { hits.remove("phone"); hits.remove("phone_more"); }
        if (modal) { hits.remove("registration_notice"); hits.remove("winter_notice"); }
        if (hits.contains("quest_dialog")) {
            return hits.contains("tutorial_visible") ? "quest_dialog" : "ambiguous_overlay";
        }
        boolean world=hits.remove("world_hud");
        boolean notice=hits.contains("registration_notice") || hits.contains("winter_notice");
        if (notice && !world) return "ambiguous_overlay";
        if (world && (hits.isEmpty() || notice) && dim(frame)) return "dim_or_transition";
        if (hits.size()>1) return "ambiguous_overlay";
        if (hits.size()==1) return hits.iterator().next();
        // Be conservative about an unrecognised popup behind the HUD.
        if (world) {
            for (Test t : tests) {
                if ((t.state.startsWith("gps") || t.state.equals("menu") ||
                        t.state.equals("registration_notice") || t.state.startsWith("command") ||
                        t.state.equals("statistics") || t.state.equals("chat_settings")) &&
                        t.crops[0].matches(frame,scratch,0,.74))
                    return "ambiguous_overlay";
            }
        }
        return world ? "world_hud" : "unknown";
    }
}
