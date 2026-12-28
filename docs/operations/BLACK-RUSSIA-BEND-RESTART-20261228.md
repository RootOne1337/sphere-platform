# Restarting a scooter on a bend

A stop can leave the camera pointed along the road behind the bend. The normal four-metre chord can also exceed the steering limit even if the scooter is still on the line. These are separate decisions.

* With a reviewed course, a stopped camera can look at most seven degrees farther into a consistent bend. Two new observations must pass the original verification after a pan. A camera adjustment never starts the motor.
* A caller may opt into `recover_curve=True` after a low-speed obstacle stop. The scooter must be within 35 cm of the line, both fixes must agree with the first tangent and each must see a two-metre chord within 25 degrees. The next six metres must turn smoothly in one direction. The corner-cut bound remains 38 cm. The original four-metre choice wins whenever it fits.
* Check the remaining speed profile and traffic again before continuing. Reject missing release evidence, lateral jumps, ambiguous location and conflicting input. Never purchase another rental on a rejoin failure.

## Evidence on 28 December

On a winter exit a stationary pair gave a four-metre angle above 28 degrees. A two-metre chord stayed below 24. Across 108 local perturbations of that one stop, the motion model reached the 15 m departure radius within 3.8 to 4.7 s of restarting. The model omits the rental menu and live traffic. These are correlated replays of a single failure.

A second live rental used a different slot. It crossed 15 m in 11.1 s from acceptance and stopped again for traffic at 32 m. This confirms departure from that slot only. The original stop still needs a matched live repeat.

Run the paired test suites in `tests/test_black_russia_rejoin.py` and `tests/test_black_russia_parked_pan.py`.
