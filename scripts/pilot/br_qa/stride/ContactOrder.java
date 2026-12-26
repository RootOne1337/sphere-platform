package com.sphereplatform.pilot.brqa;

/**
 * Maintain stable contact slots for a complete pedal pulse. A stable Android
 * pointer ID alone does not prevent an active contact changing its array index.
 * A centred stick is retained for at most the existing pedal watchdog interval.
 */
final class ContactOrder {
    private ContactOrder() {}

    static boolean releaseSecondaryFirst(boolean stick, boolean pedal, boolean pedalFirst) {
        return stick && pedal && pedalFirst;
    }

    static boolean centreStick(boolean stick, boolean pedal, boolean pedalFirst) {
        return stick && pedal && !pedalFirst;
    }
}
