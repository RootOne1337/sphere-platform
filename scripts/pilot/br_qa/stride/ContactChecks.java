package com.sphereplatform.pilot.brqa;

/** Run on a JVM without the Android SDK. No live input or device required. */
public final class ContactChecks {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("incorrect contact order");
    }

    static final class State {
        boolean stick, pedal, pedalFirst;
        int power, turn;
        int centres, changes;
        int slot() {
            return !pedal ? -1 : (pedalFirst ? 0 : 1);
        }

        void request(int next, int steering) {
            int before = slot();
            if (next != power) {
                if (ContactOrder.releaseSecondaryFirst(stick, pedal, pedalFirst)) {
                    check(!ContactOrder.centreStick(stick, pedal, pedalFirst));
                    stick = false;
                    changes++;
                }
                check(before == slot());
                pedal = false;
            }
            if (steering != 0) stick = true;
            else if (ContactOrder.centreStick(stick, pedal, pedalFirst)) centres++;
            else stick = false;
            turn = steering;
            if (pedal) check(before == slot());
            if (next != 0 && !pedal) {
                pedalFirst = !stick;
                pedal = true;
            }
            power = next;
            check(pedal == (next != 0));
            check(stick || turn == 0);
            check(!stick || steering != 0 || (pedal && !pedalFirst));
        }
    }

    public static void main(String[] args) {
        // Observed handover: gas while turning, then gas and a centred stick.
        State s = new State();
        s.request(0, 7);
        s.request(1, 7);
        s.request(1, 0);
        s.request(1, 0);
        check(s.slot() == 1 && s.centres == 2);
        s.request(0, 0);
        check(!s.stick && !s.pedal);

        s = new State();
        s.request(1, 0);
        s.request(1, 8);
        s.request(0, 8);
        check(!s.pedal && s.stick && s.changes == 1);
        // All 9^6 short histories cover both contact orders, a brake change
        // and a return to neutral. Clear the last pair on every exit.
        for (int path = 0; path < 531441; path++) {
            State trial = new State();
            int rest = path;
            for (int i = 0; i < 6; i++, rest /= 9)
                trial.request(rest % 3 - 1, (rest / 3 % 3 - 1) * 50);
            trial.request(0, 0);
            check(!trial.pedal && !trial.stick);
        }
        System.out.println("contact traces=531441 ok");
    }
}
