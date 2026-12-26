package com.sphereplatform.pilot.brqa;

/** Both QA instruments must agree on the exact winter client. */
final class GameBuild {
    private GameBuild() {}

    static boolean accepts(int code, String version) {
        return (code == 1641 && "16.124.0".equals(version))
                || (code == 1643 && "16.124.2".equals(version));
    }
}
