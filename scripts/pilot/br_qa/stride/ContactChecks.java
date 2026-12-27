package com.sphereplatform.pilot.brqa;

/** Pure JVM checks. These are command histories, not device trials. */
public final class ContactChecks {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("incorrect contact order");
    }

    static final class State {
        boolean stick, pedal;
        int power, starts, ups, stickStarts;
        void request(int next, int steering) {
            if (ContactOrder.restartStick(stick, power, next)) stick = false;
            if (power != next) {
                check(!stick);
                if (pedal) ups++;
                pedal = next != 0;
                if (pedal) starts++;
                power = next;
            }
            if (!stick && steering != 0) stickStarts++;
            stick = steering != 0;
            check(pedal == (power != 0));
            check(starts - ups == (pedal ? 1 : 0));
        }
    }

    public static void main(String[] args) {
        check(!ContactOrder.valid(true, true, false));
        check(ContactOrder.valid(true, true, true));
        check(ContactOrder.valid(true, false, false));
        check(ContactOrder.valid(false, true, false));
        State t = new State();
        // Trial 1250: pedal kept on while the wheel returns to centre.
        t.request(0, 7);
        t.request(1, 7);
        t.request(1, 0);
        t.request(1, 0);
        check(t.starts == 1 && t.ups == 0 && !t.stick);
        t.request(0, 0);
        check(!t.stick && !t.pedal && t.ups == 1);

        // Trial 1800: the wheel remains deflected through an entire pulse.
        t = new State();
        t.request(0, -22);
        t.request(1, -25);
        t.request(1, -14);
        t.request(0, -24);
        t.request(0, -19);
        t.request(0, -13);
        check(t.stickStarts == 3 && t.starts == 1 && t.ups == 1 && t.stick && !t.pedal);

        for (int path = 0; path < 531441; path++) {
            State trial = new State();
            int rest = path;
            for (int i = 0; i < 6; i++, rest /= 9)
                trial.request(rest % 3 - 1, (rest / 3 % 3 - 1) * 50);
            trial.request(0, 0);
            check(!trial.pedal && !trial.stick && trial.starts == trial.ups);
        }
        System.out.println("contact traces=531441 ok");
    }
}
