"""Synthetic store-surveillance video generator for SafeAisle Demo Mode.

Creates three synchronised 46 s / 15 fps clips that reproduce a realistic
multi-camera journey:

    CAM_01  Aisle 7  - shopper loiters in the high-value aisle (LOITERING)
    CAM_02  Corridor - the same shopper walks around the checkout lanes and
                       reaches the exit gate (BYPASS_CHECKOUT escalation)
    CAM_03  Staff door - unauthorised entry (UNAUTHORIZED_ZONE) plus the
                       suspect passing the exit vestibule (2nd Re-ID hop)

Run:  python -m cv_pipeline.generate_sample_videos [--outdir videos] [--force]
"""

from __future__ import annotations

import argparse
import math
import os
from dataclasses import dataclass, field

import cv2
import numpy as np

from .video_io import VideoWriter

W, H, FPS = 960, 540, 15
DURATION = 46.0

# BGR palettes -------------------------------------------------------------
RED_JACKET = (46, 44, 196)
RED_JACKET_DK = (32, 30, 150)
BLUE_JACKET = (186, 108, 44)
BLUE_JACKET_DK = (140, 78, 28)
YELLOW_JACKET = (52, 178, 232)
YELLOW_JACKET_DK = (30, 132, 186)
PURPLE_JACKET = (176, 74, 126)
PURPLE_JACKET_DK = (128, 50, 92)
SKIN = (168, 190, 226)
SKIN_DK = (140, 162, 200)
DARK_PANTS = (124, 84, 52)      # blue jeans
LIGHT_PANTS = (176, 178, 182)   # light chinos
STAFF_PANTS = (74, 66, 58)


# ---------------------------------------------------------------------------
# drawing primitives
# ---------------------------------------------------------------------------
def quad(img, pts, color, alpha: float = 1.0):
    poly = np.array(pts, dtype=np.int32)
    if alpha >= 1.0:
        cv2.fillPoly(img, [poly], color, lineType=cv2.LINE_AA)
    else:
        overlay = img.copy()
        cv2.fillPoly(overlay, [poly], color, lineType=cv2.LINE_AA)
        cv2.addWeighted(overlay, alpha, img, 1 - alpha, 0, img)


def text(img, s, org, scale=0.5, color=(240, 240, 240), thick=1, align="left"):
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), _ = cv2.getTextSize(s, font, scale, thick)
    x, y = org
    if align == "center":
        x -= tw // 2
    elif align == "right":
        x -= tw
    cv2.putText(img, s, (int(x), int(y)), font, scale, color, thick, cv2.LINE_AA)
    return tw, th


def floor_gradient(img, top_y: int, bottom_color, top_color):
    h = img.shape[0] - top_y
    for i in range(h):
        t = i / max(h - 1, 1)
        col = tuple(int(top_color[c] + (bottom_color[c] - top_color[c]) * t) for c in range(3))
        cv2.line(img, (0, top_y + i), (W, top_y + i), col)


def perspective_tiles(img, horizon_y: int, bottom_y: int, vp_x: int, spacing: float, color):
    """Floor tile grid converging on a vanishing point."""
    rows = 16
    for i in range(1, rows + 1):
        t = (i / rows) ** 1.7
        y = int(horizon_y + (bottom_y - horizon_y) * t)
        cv2.line(img, (0, y), (W, y), color, 1, cv2.LINE_AA)
    for k in range(-14, 15):
        x_bottom = int(vp_x + k * spacing * 3.2)
        cv2.line(img, (vp_x, horizon_y), (x_bottom, bottom_y), color, 1, cv2.LINE_AA)


def shelving_unit(img, x0, y0, x1, y1, body, shelf_col, items=True, rows=5, seed=1):
    rng = np.random.default_rng(seed)
    cv2.rectangle(img, (x0, y0), (x1, y1), body, -1, cv2.LINE_AA)
    cv2.rectangle(img, (x0, y0), (x1, y1), (30, 32, 36), 2, cv2.LINE_AA)
    step = (y1 - y0) / rows
    for r in range(rows):
        sy = int(y0 + r * step + step * 0.82)
        cv2.line(img, (x0 + 4, sy), (x1 - 4, sy), shelf_col, 3, cv2.LINE_AA)
        if not items:
            continue
        x = x0 + 8
        while x < x1 - 14:
            w = int(rng.integers(12, 26))
            hgt = int(step * float(rng.uniform(0.28, 0.5)))
            col = (int(rng.integers(40, 230)), int(rng.integers(40, 230)), int(rng.integers(40, 230)))
            cv2.rectangle(img, (x, sy - hgt), (x + w, sy - 2), col, -1, cv2.LINE_AA)
            cv2.rectangle(img, (x, sy - hgt), (x + w, sy - 2), (20, 20, 24), 1, cv2.LINE_AA)
            x += w + int(rng.integers(3, 9))


def ceiling_lights(img, y0, y1, count=4):
    for i in range(count):
        x = int(W * (i + 0.5) / count)
        w = int(W * 0.10)
        glow = img.copy()
        cv2.ellipse(glow, (x, (y0 + y1) // 2), (w, 12), 0, 0, 360, (235, 238, 240), -1, cv2.LINE_AA)
        cv2.addWeighted(glow, 0.35, img, 0.65, 0, img)
        cv2.ellipse(img, (x, (y0 + y1) // 2), (w // 2, 7), 0, 0, 360, (250, 250, 248), -1, cv2.LINE_AA)


def person(img, cx: float, feet_y: float, height: float, jacket, pants, *, phase=0.0,
           facing=1, carry=None, hair=(38, 34, 32), skin=SKIN, backpack=None):
    """Draw a simple but readable human figure. feet_y is the ground contact point."""
    h = float(height)
    cx = float(cx)
    head_r = 0.072 * h
    head_cy = feet_y - 0.915 * h
    shoulder_y = head_cy + head_r * 1.25
    hip_y = feet_y - 0.44 * h
    shoulder_w = 0.185 * h
    leg_w = max(3, int(0.062 * h))
    arm_w = max(3, int(0.05 * h))
    swing = math.sin(phase)
    lift = abs(swing) * 0.03 * h

    # contact shadow
    shadow = img.copy()
    cv2.ellipse(shadow, (int(cx), int(feet_y)), (int(0.16 * h), int(0.022 * h)), 0, 0, 360,
                (40, 40, 42), -1, cv2.LINE_AA)
    cv2.addWeighted(shadow, 0.12, img, 0.88, 0, img)

    # legs
    for side, s in ((-1, -1.0), (1, 1.0)):
        hip_x = cx + side * 0.045 * h
        foot_x = hip_x + s * swing * 0.09 * h * facing
        knee_x = (hip_x + foot_x) / 2 + s * 0.01 * h
        knee_y = (hip_y + feet_y) / 2 - lift
        cv2.line(img, (int(hip_x), int(hip_y)), (int(knee_x), int(knee_y)), pants, leg_w, cv2.LINE_AA)
        cv2.line(img, (int(knee_x), int(knee_y)), (int(foot_x), int(feet_y - lift * 0.4)), pants,
                 leg_w, cv2.LINE_AA)
        shoe = (24, 24, 28)
        cv2.ellipse(img, (int(foot_x + 0.01 * h * facing), int(feet_y - lift * 0.4)),
                    (int(0.045 * h), max(3, int(0.018 * h))), 0, 0, 360, shoe, -1, cv2.LINE_AA)

    if backpack is not None:
        bx = cx - facing * 0.125 * h
        bw2, bh2 = 0.075 * h, 0.26 * h
        cv2.rectangle(img, (int(bx - bw2), int(shoulder_y + 0.02 * h)),
                      (int(bx + bw2), int(shoulder_y + 0.02 * h + bh2)), backpack, -1, cv2.LINE_AA)
        cv2.rectangle(img, (int(bx - bw2), int(shoulder_y + 0.02 * h)),
                      (int(bx + bw2), int(shoulder_y + 0.02 * h + bh2)),
                      tuple(int(c * 0.65) for c in backpack), 2, cv2.LINE_AA)

    # torso (jacket)
    torso_pts = np.array([
        [cx - shoulder_w, shoulder_y],
        [cx + shoulder_w, shoulder_y],
        [cx + shoulder_w * 0.86, hip_y + 0.01 * h],
        [cx - shoulder_w * 0.86, hip_y + 0.01 * h],
    ], dtype=np.int32)
    cv2.fillPoly(img, [torso_pts], jacket, lineType=cv2.LINE_AA)
    # zip / jacket shading
    cv2.line(img, (int(cx), int(shoulder_y + 0.01 * h)), (int(cx), int(hip_y)),
             tuple(int(c * 0.72) for c in jacket), max(1, int(0.012 * h)), cv2.LINE_AA)
    cv2.polylines(img, [torso_pts], True, tuple(int(c * 0.55) for c in jacket),
                  max(1, int(0.008 * h)), cv2.LINE_AA)

    # arms
    for side, s in ((-1, 1.0), (1, -1.0)):
        sh_x = cx + side * shoulder_w * 0.92
        elbow_x = sh_x + side * 0.02 * h + s * swing * 0.035 * h
        elbow_y = shoulder_y + 0.14 * h
        hand_x = elbow_x + s * swing * 0.045 * h
        hand_y = elbow_y + 0.14 * h
        cv2.line(img, (int(sh_x), int(shoulder_y + 0.01 * h)), (int(elbow_x), int(elbow_y)),
                 jacket, arm_w, cv2.LINE_AA)
        cv2.line(img, (int(elbow_x), int(elbow_y)), (int(hand_x), int(hand_y)), jacket, arm_w,
                 cv2.LINE_AA)
        cv2.circle(img, (int(hand_x), int(hand_y)), max(3, int(0.022 * h)), skin, -1, cv2.LINE_AA)

    # neck + head
    cv2.line(img, (int(cx), int(head_cy + head_r * 0.7)), (int(cx), int(shoulder_y + 2)),
             skin, max(3, int(0.045 * h)), cv2.LINE_AA)
    cv2.circle(img, (int(cx), int(head_cy)), int(head_r), skin, -1, cv2.LINE_AA)
    # hair cap
    cv2.ellipse(img, (int(cx), int(head_cy - head_r * 0.22)), (int(head_r), int(head_r * 0.86)),
                0, 180, 360, hair, -1, cv2.LINE_AA)
    # facial features: they exist so the face detector has something to find
    # (and destroy) before a frame ever leaves the pipeline
    eye_r = max(1, int(head_r * 0.15))
    eye_y = int(head_cy + head_r * 0.05)
    eye_dx = int(head_r * 0.34)
    for sx in (-1, 1):
        cv2.circle(img, (int(cx + sx * eye_dx), eye_y), eye_r, (52, 46, 44), -1, cv2.LINE_AA)
        cv2.line(img, (int(cx + sx * eye_dx - head_r * 0.20), eye_y - int(head_r * 0.28)),
                 (int(cx + sx * eye_dx + head_r * 0.20), eye_y - int(head_r * 0.30)),
                 (60, 52, 48), max(1, int(head_r * 0.10)), cv2.LINE_AA)
    cv2.line(img, (int(cx), eye_y + int(head_r * 0.1)), (int(cx), eye_y + int(head_r * 0.42)),
             SKIN_DK, max(1, int(head_r * 0.10)), cv2.LINE_AA)
    cv2.line(img, (int(cx - head_r * 0.24), eye_y + int(head_r * 0.62)),
             (int(cx + head_r * 0.24), eye_y + int(head_r * 0.62)),
             (86, 74, 92), max(1, int(head_r * 0.11)), cv2.LINE_AA)

    if carry is not None:
        bx = cx + facing * 0.20 * h
        bw, bh = int(0.10 * h), int(0.075 * h)
        by = hip_y - 0.02 * h
        cv2.rectangle(img, (int(bx - bw / 2), int(by - bh)), (int(bx + bw / 2), int(by)), carry, -1,
                      cv2.LINE_AA)
        cv2.rectangle(img, (int(bx - bw / 2), int(by - bh)), (int(bx + bw / 2), int(by)), (25, 25, 28),
                      1, cv2.LINE_AA)


def height_for(feet_y: float) -> float:
    """Perspective-aware person height."""
    return 132.0 + 128.0 * min(max(feet_y / H, 0.0), 1.0)


# ---------------------------------------------------------------------------
# keyframed motion
# ---------------------------------------------------------------------------
@dataclass
class Segment:
    t0: float
    t1: float
    p0: tuple[float, float]
    p1: tuple[float, float]


@dataclass
class Actor:
    name: str
    jacket: tuple
    pants: tuple
    segments: list[Segment] = field(default_factory=list)
    carry: tuple | None = None
    backpack: tuple | None = None
    hair: tuple = (38, 34, 32)
    skin: tuple = SKIN

    def position(self, t: float):
        if not self.segments:
            return None
        if t < self.segments[0].t0:
            return None
        for seg in self.segments:
            if t <= seg.t1:
                span = max(seg.t1 - seg.t0, 1e-6)
                k = min(max((t - seg.t0) / span, 0.0), 1.0)
                x = seg.p0[0] + (seg.p1[0] - seg.p0[0]) * k
                y = seg.p0[1] + (seg.p1[1] - seg.p0[1]) * k
                return x, y
        seg = self.segments[-1]
        return seg.p1

    def speed(self, t: float) -> float:
        for seg in self.segments:
            if seg.t0 <= t <= seg.t1:
                dist = math.dist(seg.p0, seg.p1)
                return dist / max(seg.t1 - seg.t0, 1e-6)
        return 0.0


def draw_actor(img, actor: Actor, t: float, phase: float):
    pos = actor.position(t)
    if pos is None:
        return
    x, y = pos
    if x < -120 or x > W + 120:
        return
    h = height_for(y)
    facing = 1
    for seg in actor.segments:
        if seg.t0 <= t <= seg.t1:
            facing = 1 if seg.p1[0] >= seg.p0[0] else -1
            break
    person(img, x, y, h, actor.jacket, actor.pants, phase=phase, facing=facing,
           carry=actor.carry, hair=actor.hair, skin=actor.skin, backpack=actor.backpack)


# ---------------------------------------------------------------------------
# scenes
# ---------------------------------------------------------------------------
def scene_aisle() -> np.ndarray:
    img = np.zeros((H, W, 3), np.uint8)
    # back wall + ceiling
    cv2.rectangle(img, (0, 0), (W, 150), (72, 74, 78), -1)
    floor_gradient(img, 140, (128, 130, 132), (96, 98, 100))
    ceiling_lights(img, 4, 30)
    # wall signage
    cv2.rectangle(img, (330, 34), (640, 104), (36, 40, 46), -1, cv2.LINE_AA)
    cv2.rectangle(img, (330, 34), (640, 104), (240, 196, 64), 2, cv2.LINE_AA)
    text(img, "AISLE 7", (350, 72), 0.85, (240, 240, 240), 2)
    text(img, "HIGH VALUE ELECTRONICS", (350, 94), 0.44, (240, 196, 64), 1)
    # left shelving unit (perspective)
    quad(img, [(0, 132), (238, 150), (232, 470), (0, 520)], (46, 50, 58))
    quad(img, [(6, 146), (228, 162), (224, 452), (6, 496)], (58, 63, 72))
    for i in range(5):
        y0 = 170 + i * 56
        quad(img, [(10, y0), (224, y0 - 8), (224, y0 + 6), (10, y0 + 14)], (86, 92, 102))
        for j in range(6):
            x0 = 18 + j * 34
            col = ((40 + j * 27) % 220, (90 + i * 23) % 220, (150 + i * 17) % 220)
            quad(img, [(x0, y0 - 30 + i), (x0 + 26, y0 - 32 + i), (x0 + 26, y0 - 2), (x0, y0 - 1)], col)
    # right glass cabinet
    quad(img, [(760, 132), (960, 118), (960, 540), (770, 500)], (40, 44, 50))
    quad(img, [(772, 148), (952, 136), (952, 528), (782, 492)], (58, 74, 88))
    for i in range(4):
        y0 = 190 + i * 82
        quad(img, [(776, y0), (948, y0 - 10), (948, y0 + 6), (776, y0 + 16)], (104, 120, 132))
        for j in range(5):
            x0 = 790 + j * 32
            col = ((120 + j * 21) % 235, (150 + i * 15) % 235, (200 + j * 11) % 235)
            quad(img, [(x0, y0 - 34), (x0 + 22, y0 - 36), (x0 + 22, y0 - 4), (x0, y0 - 2)], col)
    # glass sheen
    quad(img, [(800, 140), (860, 136), (900, 520), (840, 524)], (200, 215, 225), 0.10)
    # staff door (top-left)
    cv2.rectangle(img, (18, 16), (206, 118), (34, 36, 40), -1, cv2.LINE_AA)
    cv2.rectangle(img, (26, 24), (198, 112), (58, 62, 70), -1, cv2.LINE_AA)
    cv2.rectangle(img, (26, 24), (198, 112), (150, 152, 156), 2, cv2.LINE_AA)
    cv2.rectangle(img, (46, 62), (178, 92), (32, 32, 176), -1, cv2.LINE_AA)
    text(img, "STAFF ONLY", (112, 84), 0.5, (250, 250, 250), 1, "center")
    cv2.circle(img, (186, 68), 4, (200, 200, 200), -1, cv2.LINE_AA)
    # floor tiles
    perspective_tiles(img, 140, H, 480, 46, (112, 114, 116))
    # price tags on floor edge / endcap
    cv2.rectangle(img, (700, 452), (742, 496), (44, 44, 48), -1, cv2.LINE_AA)
    text(img, "SALE", (721, 480), 0.4, (60, 60, 230), 1, "center")
    return img


def scene_corridor() -> np.ndarray:
    img = np.zeros((H, W, 3), np.uint8)
    cv2.rectangle(img, (0, 0), (W, 120), (66, 68, 72), -1)
    floor_gradient(img, 112, (134, 136, 138), (100, 102, 104))
    ceiling_lights(img, 0, 26, 5)
    perspective_tiles(img, 112, H, 500, 52, (116, 118, 120))
    # back wall details: price boards
    cv2.rectangle(img, (300, 26), (700, 96), (40, 44, 50), -1, cv2.LINE_AA)
    text(img, "CHECKOUT", (330, 62), 0.62, (235, 235, 235), 2)
    text(img, "LANES 1 - 4", (330, 86), 0.42, (120, 200, 130), 1)
    # exit sign right
    cv2.rectangle(img, (846, 24), (952, 84), (30, 30, 34), -1, cv2.LINE_AA)
    text(img, "EXIT", (899, 58), 0.55, (80, 230, 90), 2, "center")
    text(img, "->", (899, 78), 0.5, (80, 230, 90), 1, "center")
    # checkout counters (two lanes) with perspective
    for idx, (y0, y1) in enumerate([(120, 232), (356, 470)]):
        quad(img, [(330, y0 + 22), (700, y0), (700, y1), (330, y1 + 26)], (58, 62, 70))
        quad(img, [(340, y0 + 30), (690, y0 + 10), (690, y0 + 46), (340, y0 + 66)], (86, 92, 102))
        # conveyor belt
        quad(img, [(392, y0 + 40), (640, y0 + 22), (640, y0 + 44), (392, y0 + 62)], (40, 42, 46))
        for k in range(9):
            x = 400 + k * 26
            cv2.line(img, (x, y0 + 44), (x + 3, y0 + 26), (72, 74, 78), 1, cv2.LINE_AA)
        # till / monitor
        cv2.rectangle(img, (655, y0 - 6), (700, y0 + 34), (46, 48, 54), -1, cv2.LINE_AA)
        cv2.rectangle(img, (662, y0 - 2), (694, y0 + 18), (150, 170, 190), -1, cv2.LINE_AA)
        cv2.rectangle(img, (662, y0 - 2), (694, y0 + 18), (30, 30, 34), 1, cv2.LINE_AA)
        text(img, f"LANE {idx + 1}", (352, y0 + 96), 0.42, (200, 205, 210), 1)
        # side panel
        quad(img, [(330, y0 + 22), (352, y0 + 22), (352, y1 + 26), (330, y1 + 26)], (44, 48, 56))
    # impulse display (bottom-left shelf zone)
    shelving_unit(img, 8, 404, 292, 530, (50, 54, 62), (92, 98, 108), rows=3, seed=7)
    # exit gate: floor mat, sensor posts and beam
    quad(img, [(822, 300), (952, 288), (952, 520), (822, 532)], (56, 60, 66))
    quad(img, [(830, 310), (946, 300), (946, 508), (830, 518)], (38, 42, 48))
    for gx in (838, 928):
        cv2.rectangle(img, (gx, 156), (gx + 16, 468), (124, 128, 136), -1, cv2.LINE_AA)
        cv2.rectangle(img, (gx, 156), (gx + 16, 468), (86, 90, 98), 1, cv2.LINE_AA)
        cv2.circle(img, (gx + 8, 150), 9, (140, 144, 152), -1, cv2.LINE_AA)
        cv2.circle(img, (gx + 8, 150), 4, (90, 230, 120), -1, cv2.LINE_AA)
    cv2.rectangle(img, (830, 156), (952, 176), (64, 68, 76), -1, cv2.LINE_AA)
    text(img, "EXIT", (890, 172), 0.44, (90, 232, 120), 1, "center")
    text(img, ">>", (890, 400), 1.0, (70, 200, 100), 2, "center")
    return img


def scene_staff_exit() -> np.ndarray:
    img = np.zeros((H, W, 3), np.uint8)
    cv2.rectangle(img, (0, 0), (W, 130), (70, 72, 76), -1)
    floor_gradient(img, 122, (126, 128, 130), (94, 96, 98))
    ceiling_lights(img, 0, 24, 4)
    perspective_tiles(img, 122, H, 480, 48, (110, 112, 114))
    # staff door left
    cv2.rectangle(img, (26, 52), (268, 330), (36, 38, 42), -1, cv2.LINE_AA)
    cv2.rectangle(img, (36, 62), (258, 322), (58, 62, 70), -1, cv2.LINE_AA)
    cv2.rectangle(img, (36, 62), (258, 322), (150, 152, 156), 2, cv2.LINE_AA)
    cv2.line(img, (147, 66), (147, 318), (44, 46, 52), 2, cv2.LINE_AA)
    cv2.rectangle(img, (62, 96), (232, 132), (34, 34, 180), -1, cv2.LINE_AA)
    text(img, "STAFF ONLY", (147, 120), 0.55, (250, 250, 250), 1, "center")
    cv2.circle(img, (232, 200), 5, (205, 205, 205), -1, cv2.LINE_AA)
    cv2.rectangle(img, (36, 276), (258, 292), (44, 44, 48), -1, cv2.LINE_AA)
    text(img, "AUTHORISED PERSONNEL", (147, 288), 0.36, (205, 205, 210), 1, "center")
    # wall poster
    cv2.rectangle(img, (330, 40), (520, 116), (44, 48, 54), -1, cv2.LINE_AA)
    text(img, "SECURITY", (350, 74), 0.5, (230, 230, 235), 1)
    text(img, "CAMERAS IN USE", (350, 98), 0.38, (150, 200, 220), 1)
    # exit gate right: floor mat, sensor posts, beam
    quad(img, [(680, 268), (952, 250), (952, 528), (680, 540)], (58, 62, 68))
    quad(img, [(694, 282), (944, 266), (944, 512), (694, 522)], (40, 44, 50))
    for gx in (706, 902):
        cv2.rectangle(img, (gx, 138), (gx + 18, 470), (126, 130, 138), -1, cv2.LINE_AA)
        cv2.rectangle(img, (gx, 138), (gx + 18, 470), (84, 88, 96), 1, cv2.LINE_AA)
        cv2.circle(img, (gx + 9, 132), 10, (140, 144, 152), -1, cv2.LINE_AA)
        cv2.circle(img, (gx + 9, 132), 4, (90, 230, 120), -1, cv2.LINE_AA)
    cv2.rectangle(img, (700, 138), (928, 160), (64, 68, 76), -1, cv2.LINE_AA)
    text(img, "EXIT", (814, 155), 0.46, (90, 232, 120), 1, "center")
    text(img, ">>", (814, 400), 1.1, (70, 205, 100), 2, "center")
    cv2.rectangle(img, (680, 138), (952, 528), (150, 154, 160), 2, cv2.LINE_AA)
    text(img, "EXIT GATE", (814, 534), 0.46, (170, 174, 180), 1, "center")
    # checkout corner bottom-left
    quad(img, [(290, 360), (520, 342), (520, 400), (290, 420)], (60, 64, 72))
    quad(img, [(300, 368), (512, 352), (512, 380), (300, 396)], (88, 94, 104))
    cv2.rectangle(img, (474, 330), (516, 366), (46, 48, 54), -1, cv2.LINE_AA)
    cv2.rectangle(img, (480, 334), (510, 352), (150, 170, 190), -1, cv2.LINE_AA)
    text(img, "LANE 3", (404, 440), 0.42, (200, 205, 210), 1, "center")
    # wall-mounted fire extinguisher
    cv2.rectangle(img, (566, 232), (620, 312), (52, 54, 60), -1, cv2.LINE_AA)
    cv2.rectangle(img, (582, 244), (606, 296), (42, 42, 196), -1, cv2.LINE_AA)
    cv2.rectangle(img, (588, 232), (600, 246), (60, 60, 64), -1, cv2.LINE_AA)
    cv2.circle(img, (594, 246), 6, (36, 36, 40), -1, cv2.LINE_AA)
    return img


# ---------------------------------------------------------------------------
# actor scripts
# ---------------------------------------------------------------------------
def actors_cam01() -> list[Actor]:
    suspect = Actor(
        "suspect", RED_JACKET, DARK_PANTS, backpack=(46, 52, 62), hair=(30, 26, 24),
        segments=[
            Segment(1.6, 6.0, (1010, 470), (520, 458)),
            Segment(6.0, 9.4, (520, 458), (498, 432)),
            Segment(9.4, 12.4, (498, 432), (534, 456)),
            Segment(12.4, 15.6, (534, 456), (492, 430)),
            Segment(15.6, 18.2, (492, 430), (548, 452)),
            Segment(18.2, 22.4, (548, 452), (1020, 462)),
        ],
    )
    suspect.carry = (58, 96, 170)
    passerby = Actor(
        "passerby", PURPLE_JACKET, LIGHT_PANTS, hair=(48, 40, 34),
        segments=[
            Segment(26.5, 34.0, (-70, 502), (1030, 508)),
        ],
    )
    return [suspect, passerby]


def actors_cam02() -> list[Actor]:
    shopper = Actor(
        "shopper", BLUE_JACKET, LIGHT_PANTS, hair=(70, 58, 40),
        segments=[
            Segment(1.2, 8.0, (980, 320), (300, 318)),
            Segment(8.0, 9.2, (300, 318), (110, 330)),
            Segment(9.2, 10.4, (110, 330), (-70, 332)),
            # returns later, this time through a checkout lane
            Segment(33.0, 34.6, (-70, 500), (150, 500)),
            Segment(34.6, 36.2, (150, 500), (214, 468)),
            Segment(36.2, 37.8, (214, 462), (410, 330)),
            Segment(37.8, 40.8, (410, 330), (700, 326)),
            Segment(40.8, 42.6, (700, 326), (900, 330)),
            Segment(42.6, 44.2, (900, 330), (1030, 334)),
        ],
    )
    suspect = Actor(
        "suspect", RED_JACKET, DARK_PANTS, backpack=(46, 52, 62), hair=(30, 26, 24),
        segments=[
            Segment(18.6, 21.0, (-70, 500), (150, 502)),
            Segment(21.0, 29.4, (150, 502), (884, 500)),
            Segment(29.4, 31.4, (884, 500), (1030, 504)),
        ],
    )
    suspect.carry = (58, 96, 170)
    return [shopper, suspect]


def actors_cam03() -> list[Actor]:
    intruder = Actor(
        "intruder", YELLOW_JACKET, STAFF_PANTS, hair=(36, 30, 26),
        segments=[
            Segment(1.4, 5.0, (980, 340), (300, 322)),
            Segment(5.0, 6.4, (300, 330), (168, 300)),
            Segment(6.4, 11.0, (168, 300), (184, 304)),
            Segment(11.0, 12.4, (184, 304), (306, 336)),
            Segment(12.4, 15.6, (306, 330), (1010, 342)),
        ],
    )
    suspect = Actor(
        "suspect", RED_JACKET, DARK_PANTS, backpack=(46, 52, 62), hair=(30, 26, 24),
        segments=[
            Segment(31.0, 34.0, (-70, 480), (400, 470)),
            Segment(34.0, 36.6, (400, 470), (862, 468)),
            Segment(36.6, 38.6, (862, 468), (1030, 474)),
        ],
    )
    suspect.carry = (58, 96, 170)
    return [intruder, suspect]


def render(scene_fn, actors, out_path: str, hud: str) -> str:
    background = scene_fn()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    total = int(DURATION * FPS)
    phases = {a.name: 0.0 for a in actors}
    writer = VideoWriter(out_path, fps=FPS, crf=24, preset="medium")
    for i in range(total):
        t = i / FPS
        frame = background.copy()
        for actor in actors:
            speed = actor.speed(t)
            phases[actor.name] += speed * 0.055
            draw_actor(frame, actor, t, phases[actor.name])
        # subtle vignette + timestamp overlay baked into the source (camera OSD)
        ts = f"2026-02-14 18:0{4 + int(t // 60)}:{int(t % 60):02d}"
        cv2.putText(frame, f"{hud}  {ts}", (16, H - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.44,
                    (210, 214, 218), 1, cv2.LINE_AA)
        writer.write(frame)
    writer.close()
    return out_path


DEMO_JOBS = [
    ("cam_01_aisle.mp4", scene_aisle, actors_cam01, "CAM_01 AISLE-7"),
    ("cam_02_corridor_checkout.mp4", scene_corridor, actors_cam02, "CAM_02 CORRIDOR"),
    ("cam_03_staff_exit.mp4", scene_staff_exit, actors_cam03, "CAM_03 STAFF/EXIT"),
]


def generate_all(outdir: str, force: bool = False, verbose: bool = False) -> list[str]:
    """Render every demo clip that is missing (or all of them with force=True)."""
    os.makedirs(outdir, exist_ok=True)
    written: list[str] = []
    for filename, scene_fn, actors_fn, hud in DEMO_JOBS:
        path = os.path.join(outdir, filename)
        if os.path.exists(path) and not force:
            if verbose:
                print(f"[skip] {path} exists (use --force to regenerate)")
            continue
        render(scene_fn, actors_fn(), path, hud)
        written.append(path)
        if verbose:
            print(f"[ok] {path} ({os.path.getsize(path) / 1e6:.1f} MB, {DURATION:.0f}s @ {FPS}fps)")
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate SafeAisle demo videos")
    parser.add_argument("--outdir", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "videos"))
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args()
    generate_all(args.outdir, force=args.force, verbose=True)


if __name__ == "__main__":
    main()
