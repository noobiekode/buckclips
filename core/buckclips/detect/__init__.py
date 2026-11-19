"""Highlight detection: fuse signals, propose clips, rank them (analysis §4).

Public interface::

    from buckclips.detect import DETECT_CANDIDATES, fuse, short_candidates, long_candidates
"""

from buckclips.detect.candidates import long_candidates, pick_peaks, short_candidates
from buckclips.detect.fusion import Fusion, fuse, robust_z
from buckclips.detect.rank import DETECT_RANK, estimate_cost
from buckclips.detect.stage import DETECT_CANDIDATES

__all__ = [
    "DETECT_CANDIDATES",
    "DETECT_RANK",
    "Fusion",
    "estimate_cost",
    "fuse",
    "long_candidates",
    "pick_peaks",
    "robust_z",
    "short_candidates",
]
