"""Edit plans and rendering (ADR 0004, 0005, 0023).

Public interface::

    from buckclips.render import PLAN, RENDER, render_plan

``PLAN`` turns ``selection.json`` into ``plans/<id>.json``; ``RENDER`` turns every
plan into ``clips/<id>/video.mp4`` with one FFmpeg filtergraph per clip.
"""

from buckclips.render.plan import PLAN, make_plan
from buckclips.render.reframe import motion_track
from buckclips.render.stage import RENDER, RenderError, render_plan

__all__ = ["PLAN", "RENDER", "RenderError", "make_plan", "motion_track", "render_plan"]
