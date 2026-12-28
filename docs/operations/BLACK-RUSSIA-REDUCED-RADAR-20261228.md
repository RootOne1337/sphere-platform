# Passive heading measurements at small radar sizes

Evaluate `black_russia_small_arrow.fallback` only after a normal contour read rejects an ambiguous arrow. Input must be a 234 × 234 BGR crop reduced by area sampling to the specified 117 or 156 pixel side and normalized back with bilinear interpolation. An output is a camera-relative angle. Uncertain results stay missing. A map match, coordinate, velocity and movement decision all require independent evidence.

The two-tone fit checks both halves of the glyph and refuses incompatible grids, extra marks and missing pixels. Tests include negative controls, repeatability and a known-angle sweep using an independently rendered polygon.

## Local observations

On the reviewed 512 plus 246 walking observations the 117-pixel contour returned 660 headings. The secondary method recovered 94 of the remaining 98. On the 156-pixel input the contour returned 742, and the secondary method recovered 13 of the remaining 16. In the first 512 samples at 117 pixels, 95 percent of recovered headings differed from the full-size contour by at most 5.11 degrees. The full-size contour is a comparison measurement with its own error.

All 513 scooter arrow contours in the paired sample already passed. This does not certify their absolute positions. The samples are resampled crops from prior clips, including many correlated frames. Native low-resolution captures with different UI scaling, texture quality, motion and frame timing still need independent validation. No live controller switches resolution here.
