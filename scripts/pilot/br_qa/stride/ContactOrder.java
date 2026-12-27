package com.sphereplatform.pilot.brqa;

/**
 * An accelerator or brake owns pointer zero until ACTION_UP. Steering may
 * come and go on pointer one. Never promote a held steering contact into
 * a two-finger gesture when adding a new pedal.
 */
final class ContactOrder {
    private ContactOrder() {}

    static boolean restartStick(boolean stick, int before, int next) {
        return stick && before != next;
    }

    static boolean valid(boolean stick, boolean pedal, boolean pedalFirst) {
        return !stick || !pedal || pedalFirst;
    }
}
