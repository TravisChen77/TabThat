"""Standalone monocular guitar tracker. See VISION.md for coordinate conventions."""

import argparse
import hashlib
import json
import time
from collections import deque
from pathlib import Path

import cv2 as cv
import numpy as np

W, H = 900, 120
DEFAULT_MAX_SIDE = 1280
MAX_FRET = 19
CONTACT_SPEED_LIMIT = 2
MIN_CUTOFF = 1.0
BETA = 0.05
RECT = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
TIPS = dict(index=8, middle=12, ring=16, pinky=20)


def project(matrix, points):
    return cv.perspectiveTransform(np.float32(points).reshape(-1, 1, 2), matrix)[:, 0]


def grid(count):
    distances = 1 - 2 ** (-np.arange(count + 1) / 12)
    return W * distances / distances[-1]


def peaks(strip, support):
    # Vertical edge support along each column, robust to crossings with strings.
    grad = np.abs(cv.Sobel(strip, cv.CV_32F, 1, 0))
    evidence = ((grad > 38) & support).mean(axis=0)
    score = cv.GaussianBlur(evidence[None], (7, 1), 1.4)[0]
    selected = []
    for x in np.argsort(-score):
        if score[x] < 0.23:
            break
        if all(abs(x - y) > 9 for y in selected):
            selected.append(x)
    return np.sort(selected[:42])


def motion(prev, gray, quad, hands=()):
    mask = np.zeros_like(prev)
    cv.fillConvexPoly(mask, quad.astype(int), 255)
    for hand in hands:
        hull = cv.convexHull(np.rint(hand).astype(np.int32))
        padding = max(10, round(0.1 * np.ptp(hand, axis=0).max()))
        cv.fillConvexPoly(mask, hull, 0)
        cv.polylines(mask, [hull], True, 0, thickness=2 * padding)
    pts = cv.goodFeaturesToTrack(prev, 180, 0.01, 6, mask=mask)
    if pts is None or len(pts) < 8:
        return None
    nxt, ok, err = cv.calcOpticalFlowPyrLK(prev, gray, pts, None)
    good = ((ok == 1) & (err < 20)).ravel()
    if good.sum() < 8:
        return None
    mat, inliers = cv.findHomography(pts[good], nxt[good], cv.RANSAC, 2)
    if mat is None or inliers is None or inliers.sum() < max(7, good.sum() * 0.45):
        return None
    support = pts[good][inliers.ravel() == 1]
    if np.linalg.norm(np.ptp(support, axis=0)) < 0.32 * np.linalg.norm(
        quad[1] - quad[0]
    ):
        return None
    updated = cv.perspectiveTransform(quad[None], mat)[0]
    if not np.isfinite(updated).all() or not cv.isContourConvex(updated):
        return None
    area = cv.contourArea(quad)
    if abs(cv.contourArea(updated) - area) > 0.25 * area:
        return None
    return updated


def wire_spacing(expected):
    gaps = np.diff(expected)
    return np.minimum(np.r_[gaps[0], gaps], np.r_[gaps, gaps[-1]])


def assign_wire_peaks(expected, observed):
    distances = abs(expected[:, None] - observed[None, :])
    wire_ids, peak_ids = np.nonzero(distances <= 0.4 * wire_spacing(expected)[:, None])
    order = np.argsort(distances[wire_ids, peak_ids], kind="stable")
    assigned = np.full(len(expected), np.nan)
    used = np.zeros(len(observed), dtype=bool)
    for candidate in order:
        wire_id, peak_id = wire_ids[candidate], peak_ids[candidate]
        if np.isfinite(assigned[wire_id]) or used[peak_id]:
            continue
        x = observed[peak_id]
        if np.any(assigned[:wire_id] >= x) or np.any(assigned[wire_id + 1 :] <= x):
            continue
        assigned[wire_id], used[peak_id] = x, True
    return assigned


def geometry(gray, quad, count, hands=()):
    matrix = cv.getPerspectiveTransform(quad, RECT)
    strip = cv.warpPerspective(gray, matrix, (W, H))
    # Never take the crop boundary or a passing finger edge as a fret wire.
    valid = np.ones_like(strip)
    height, width = gray.shape
    if (quad < 0).any() or (quad >= [width - 1, height - 1]).any():
        valid = cv.warpPerspective(np.ones_like(gray), matrix, (W, H))
    for hand in hands:
        hull = cv.convexHull(np.int32(project(matrix, hand)))
        cv.fillConvexPoly(valid, hull, 0)
    support = cv.erode(valid, np.ones((7, 7), np.uint8)).astype(bool)
    observed = peaks(strip, support)
    expected = grid(count)
    assigned = assign_wire_peaks(expected, observed)
    matched = np.isfinite(assigned)
    xs = expected.copy()
    if matched.any():
        anchors = expected[matched]
        detected = assigned[matched]
        xs = np.interp(expected, anchors, detected)
        left_scale = right_scale = 1.0
        if len(anchors) > 1:
            scales = np.diff(detected) / np.diff(anchors)
            left_scale, right_scale = scales[0], scales[-1]
        left = expected < anchors[0]
        right = expected > anchors[-1]
        xs[left] = detected[0] + (expected[left] - anchors[0]) * left_scale
        xs[right] = detected[-1] + (expected[right] - anchors[-1]) * right_scale
    strength = ((abs(cv.Sobel(strip, cv.CV_32F, 0, 1)) > 45) & support).mean(axis=1)
    rows = np.linspace(9, H - 9, 6)
    found = []
    for i, y in enumerate(rows.astype(int)):
        k = y - 6 + strength[y - 6 : y + 7].argmax()
        found.append(bool(strength[k] > 0.27))
        if found[-1]:
            rows[i] = k
    return (matrix, xs, matched.tolist(), rows, found), observed


def align_wires(quad, matrix, xs, observed, hands):
    detected = assign_wire_peaks(xs, observed)
    matches = np.isfinite(detected)
    matched = detected[matches] - xs[matches]
    if 2 * len(matched) < len(xs):
        return None
    offset = float(np.median(matched))
    if abs(offset) <= 2:
        offset = 0.0
    scale = 0.0
    positions = xs[matches]
    if len(positions) >= 4 and np.ptp(positions) >= W / 2:
        centered_x = positions - positions.mean()
        centered_offsets = matched - matched.mean()
        x_energy = centered_x @ centered_x
        offset_energy = centered_offsets @ centered_offsets
        covariance = centered_x @ centered_offsets
        # Fit offset against expected wire x so the slope is a fractional
        # change in spacing. Require |correlation| >= 0.5 and >2px end to end.
        if offset_energy > 0 and covariance**2 >= 0.25 * x_energy * offset_energy:
            slope = covariance / x_energy
            if abs(slope) * W > 2:
                scale = float(np.clip(slope, -0.02, 0.02))
    if not offset and not scale:
        return None

    hand_regions = []
    area_covered = 0.0
    for hand in hands:
        hull = cv.convexHull(hand)
        if len(hull) >= 3:
            area, region = cv.intersectConvexConvex(quad, hull)
            if area > 0 and region is not None:
                area_covered += area
                hand_regions.append(region)
    if len(hand_regions) == 2:
        overlap, _ = cv.intersectConvexConvex(*hand_regions)
        area_covered -= max(0.0, overlap)
    if area_covered > 0.5 * cv.contourArea(quad):
        return None

    offset = float(np.clip(offset, -0.03 * W, 0.03 * W))
    anchor, target = project(np.linalg.inv(matrix), [[0, 0], [offset, 0]])
    # A positive offset moves the quad toward the detected peak in strip +x.
    aligned = quad + (target - anchor)
    if scale:
        axis = (quad[1] - quad[0]) + (quad[2] - quad[3])
        axis /= np.linalg.norm(axis)
        along_axis = (quad - quad.mean(axis=0)) @ axis
        aligned += scale * along_axis[:, None] * axis
    return aligned


def estimate_fret_range(points, in_frame, board, first, index_speed):
    mat, xs, _, _, _ = board
    first_wire = 0 if first is None else first
    last_wire = first_wire + len(xs) - 1
    lower_limit, upper_limit = first_wire - 3, last_wire + 3

    estimates = []
    for fallback, tip in enumerate(TIPS.values()):
        finger = slice(tip - 3, tip + 1)
        landmarks = points[finger][in_frame[finger]]
        if len(landmarks) < 2:
            continue
        uv = project(mat, landmarks)
        # Cropped clips can include the picking hand with no fretting hand.
        # A finger far above or below the neck cannot anchor the hand position.
        if not ((uv[:, 1] >= -0.5 * H) & (uv[:, 1] <= 1.5 * H)).any():
            continue
        x = uv[:, 0]
        # Use the nearest interval to extrapolate beyond the end wires.
        left = np.clip(np.searchsorted(xs, x, side="right") - 1, 0, len(xs) - 2)
        frets = left + (x - xs[left]) / (xs[left + 1] - xs[left])
        finite = frets[np.isfinite(frets)]
        if len(finite) < 2:
            continue
        surviving = finite[np.abs(finite - np.median(finite)) <= 2]
        if len(surviving) < 2:
            continue
        low = float(surviving.min() + first_wire - 0.5 - fallback)
        high = low + 3.5
        spread = float(np.ptp(surviving))
        # Scale the retained fraction by cluster width and fallback distance.
        confidence = (len(surviving) / 4) * 1.5 / max(1.5, spread) * 0.85**fallback
        extrapolation = max(0.0, first_wire - low, high - last_wire)
        confidence *= 1.0 - min(extrapolation, 3.0) / 6.0
        if index_speed is not None and index_speed > CONTACT_SPEED_LIMIT:
            confidence *= 0.7

        if low > upper_limit or high < lower_limit:
            continue
        low = max(low, lower_limit, 0)
        high = min(high, upper_limit, MAX_FRET)
        if low > high:
            continue
        estimates.append((low, high, confidence))
    if not estimates:
        return None
    # Prefer a cluster of agreeing fingers over an isolated landmark.
    center = np.median([a for a, _, _ in estimates])
    cluster = [row for row in estimates if abs(row[0] - center) <= 2]
    if not cluster:
        return None
    weights = [w for _, _, w in cluster]
    low, high = np.average([pair[:2] for pair in cluster], axis=0, weights=weights)
    confidence = max(weights) * len(cluster) / len(estimates)
    return dict(low=float(low), high=float(high), center=float((low + high) / 2),
                confidence=float(confidence), absolute=first is not None)


def neck_crop(quad, width, height):
    """Include the palm even when the visible neck is a narrow horizontal band."""
    low, high = quad.min(axis=0), quad.max(axis=0)
    thickness = max(np.linalg.norm(quad[0] - quad[3]), np.linalg.norm(quad[1] - quad[2]))
    pad = np.maximum(0.2 * (high - low), 1.3 * thickness)
    start = np.maximum(0, np.floor(low - pad)).astype(int)
    end = np.minimum([width, height], np.ceil(high + pad)).astype(int)
    return (*start, *end)


def anchored(board):
    """Require two separated observed wires before exporting hand predictions."""
    _, xs, matched, _, _ = board
    wires = np.flatnonzero(matched)
    return len(wires) >= 2 and np.ptp(wires) >= (len(xs) - 1) / 4


class Fingers:
    def __init__(self):
        self.previous = None
        self.previous_raw = None
        self.previous_board = None
        self.velocity = None
        self.last = -1

    def update(self, hands, board, first, top, t, frame_size):
        points = None
        if hands:

            def cost(hand):
                uv = project(board[0], hand[list(TIPS.values())])
                score = np.median(np.linalg.norm((uv - [W / 2, H / 2]) / [W, H], axis=1))
                if self.previous is not None and t - self.last <= .15:
                    score += min(.5, np.linalg.norm(hand[0] - self.previous[0]) / 250)
                return score

            if board is not None:
                points = min(hands, key=cost)
            elif self.previous is not None:
                points = min(
                    hands, key=lambda hand: np.linalg.norm(hand[0] - self.previous[0])
                )
            else:
                points = hands[0]
        if board is not None and not anchored(board):
            board = None
        old = self.previous if t - self.last <= 0.15 else None
        dt = max(0.001, t - self.last)
        previous_uv = None
        if board is not None and self.previous_board is None:
            old = None
        if old is not None and board is not None:
            # Carry the filter history with the guitar before smoothing.
            previous_uv = project(self.previous_board, old)
            inverse = np.linalg.inv(board[0])
            old = project(inverse, previous_uv)
            self.previous_raw = project(inverse @ self.previous_board, self.previous_raw)
        if points is not None:
            self.previous_board = board[0] if board is not None else None
            raw = points
            if old is not None and np.linalg.norm(points[0] - old[0]) < 100:
                rate = 2 * np.pi * dt
                derivative_alpha = rate / (1 + rate)  # 1 Hz derivative cutoff
                velocity = (raw - self.previous_raw) / dt
                self.velocity += derivative_alpha * (velocity - self.velocity)
                cutoff = MIN_CUTOFF + BETA * np.abs(self.velocity)
                alpha = rate * cutoff / (1 + rate * cutoff)
                points = old + alpha * (raw - old)
            else:
                old = None
                self.velocity = np.zeros_like(raw)
            self.previous_raw = raw
            self.previous, self.last = points, t
            extent = np.asarray(frame_size, dtype=np.float32)
            # Require real image support before and after temporal smoothing.
            in_frame = (
                (np.minimum(raw, points) >= 0)
                & (np.maximum(raw, points) < extent)
            ).all(axis=1)
        else:
            self.previous = self.previous_board = None
        if old is None:
            previous_uv = None
        output = {}
        index_speed = None
        for name, tip in TIPS.items():
            pred = output[name] = dict(
                xy=None,
                visible=points is not None and bool(in_frame[tip]),
                fret=None,
                string=None,
                confidence=0.0,
                contact="unknown",
            )
            if not pred["visible"]:
                continue
            pred["xy"] = points[tip].tolist()
            if board is None or not in_frame[tip - 1]:
                continue
            mat, xs, matched, rows, found = board
            (x, y), joint = project(mat, points[[tip, tip - 1]])
            pred["uv"] = [float(x / W), float(y / H)]
            i = int(np.searchsorted(xs, x))
            if not 0 < i < len(xs) or not 0 <= y <= H or previous_uv is None:
                continue
            if not (matched[i - 1] or matched[i]):
                continue
            phase = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            j = int(abs(rows - y).argmin())
            distance = abs(rows[j] - y)
            # Retain measured geometry even while the tip is still settling.
            if first is not None:
                pred["fret_position"] = round(float(first + i - 1 + phase), 4)
            if top and rows[0] <= y <= rows[-1]:
                row = float(np.interp(y, rows, np.arange(6)))
                pred["string_position"] = round(1 + row if top == 1 else 6 - row, 4)
            speed = np.linalg.norm(previous_uv[tip] - [x, y]) / dt / H
            if name == "index":
                index_speed = speed
            orientation = abs(y - joint[1]) / (1 + np.linalg.norm(joint - [x, y]))
            if (
                not 0.05 < phase < 0.98
                or speed > CONTACT_SPEED_LIMIT
                or distance > 9
                or orientation < 0.18
            ):
                continue
            pred["contact"] = "possible"
            pred["relative_fret"] = i
            if first is not None:
                pred["fret"] = first + i
            if top and found[j] and sum(found) >= 4 and distance < 6:
                pred["string"] = j + 1 if top == 1 else 6 - j
            # Distance across the neck affects string identity independently
            # of the tip's location between two wires.
            reliability = (0.7 + 0.2 * orientation) / (1 + 0.4 * speed)
            if not 0.1 < phase < 0.93:
                pred["near_wire"] = True
                reliability *= .85
            pred["fret_confidence"] = round(float(reliability), 3)
            pred["confidence"] = round(float(reliability * (1 - distance / 24)), 3)
        hand_fret_range = None
        if board is not None and points is not None:
            hand_fret_range = estimate_fret_range(
                points, in_frame, board, first, index_speed
            )
        return points, output, hand_fret_range


def label(frame, p, message):
    for color, width in [((0, 0, 0), 3), ((255, 255, 255), 1)]:
        cv.putText(
            frame,
            message,
            tuple(np.int32(p)),
            cv.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            width,
            cv.LINE_AA,
        )


def highlight_fret_range(frame, wires, fret_range):
    if fret_range is None or not wires:
        return
    if fret_range["low"] is None or fret_range["high"] is None:
        return
    first = wires[0]["number"] if fret_range["absolute"] else 0
    if first is None:
        return
    # Fret n occupies the space between wires n - 1 and n.
    start = max(0, int(np.ceil(fret_range["low"])) - first - 1)
    end = min(len(wires) - 1, int(np.floor(fret_range["high"])) - first)
    if start >= end:
        return
    a, b = wires[start]["line"], wires[end]["line"]
    band = np.rint([a[0], b[0], b[1], a[1]]).astype(np.int32)
    x, y, width, height = cv.boundingRect(band)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(frame.shape[1], x + width), min(frame.shape[0], y + height)
    if x0 >= x1 or y0 >= y1:
        return
    region = frame[y0:y1, x0:x1]
    tint = region.copy()
    cv.fillConvexPoly(tint, band - np.int32([x0, y0]), (187, 255, 132), cv.LINE_AA)
    cv.addWeighted(tint, 0.34, region, 0.66, 0, dst=region)


def overlay(frame, record, connections):
    highlight_fret_range(frame, record["wires"], record.get("hand_fret_range"))
    width = max(1, round(frame.shape[1] / 540))
    border_width = width + max(1, width // 2)
    board_lines = []
    board_labels = []
    for group, color in (("wires", (0, 230, 255)), ("strings", (255, 190, 50))):
        for item in record[group]:
            line = np.int32(item["line"])
            line_color = color if item["supported"] else (135, 135, 135)
            board_lines.append((line, False, line_color))
            if item["number"] is not None:
                board_labels.append((line[0], str(item["number"])))
    if "corners" in record:
        outline = np.rint(record["corners"]).astype(np.int32)
        board_lines.append((outline, True, (187, 255, 132)))
    for line, closed, _ in board_lines:
        cv.polylines(frame, [line], closed, (0, 0, 0), border_width, cv.LINE_AA)
    for line, closed, color in board_lines:
        cv.polylines(frame, [line], closed, color, width, cv.LINE_AA)
    label(frame, (10, 20), f"{record['time_s']:.3f}s  {record['mode']}")
    for point, number in board_labels:
        label(frame, point, number)
    if record["landmarks"]:
        pts = np.int32(record["landmarks"])
        for a, b in connections:
            cv.line(frame, pts[a], pts[b], (180, 100, 255), 2)
        for p in pts:
            cv.circle(frame, p, 3, (80, 255, 90), -1)
    for k, (name, pred) in enumerate(record["fingers"].items()):
        if pred["xy"]:
            cv.circle(frame, np.int32(pred["xy"]), 7, (0, 80, 255), 2)
            label(frame, np.int32(pred["xy"]) + [4, -6], name[0])
        fret = pred["fret"] or (
            "+" + str(pred["relative_fret"]) if "relative_fret" in pred else "?"
        )
        label(
            frame,
            (8, frame.shape[0] - 62 + k * 17),
            f"{name} F{fret} S{pred['string'] or '?'} {pred['confidence']:.2f}",
        )


def calibrate(frame, args):
    scale = min(1.0, 1250 / frame.shape[1], 730 / frame.shape[0])
    preview = cv.resize(frame, None, fx=scale, fy=scale)
    first, last = args.pick
    prompts = [
        f"Wire {first}, string 6 edge",
        f"Wire {last}, string 6 edge",
        f"Wire {last}, string 1 edge",
        f"Wire {first}, string 1 edge",
    ]
    clicks = []
    window = "Fretboard calibration"

    def click(event, x, y, flags, param):
        if event == cv.EVENT_LBUTTONDOWN and len(clicks) < 4:
            clicks.append([x, y])

    cv.namedWindow(window)
    cv.setMouseCallback(window, click)
    try:
        while True:
            display = preview.copy()
            if clicks:
                cv.polylines(
                    display, [np.int32(clicks)], len(clicks) == 4, (0, 255, 255), 2
                )
                for point in clicks:
                    cv.circle(display, point, 4, (0, 255, 255), -1)
            prompt = prompts[len(clicks)] if len(clicks) < 4 else "Enter to accept"
            label(display, (8, 20), prompt + "   U undo   Esc cancel")
            cv.imshow(window, display)
            key = cv.waitKey(30) & 255
            if key == 27 or cv.getWindowProperty(window, cv.WND_PROP_VISIBLE) < 1:
                raise SystemExit("Calibration cancelled")
            if key == ord("u") and clicks:
                clicks.pop()
            if key in (10, 13) and len(clicks) == 4:
                corners = np.float32(clicks) / scale
                if cv.isContourConvex(corners):
                    return dict(
                        corners=corners.tolist(), frets=args.pick, first_string=6
                    )
                clicks.clear()
    finally:
        cv.destroyAllWindows()


def run(args):
    if args.calibration is None and args.pick is None:
        raise ValueError("Calibration is required. Use --calibration or --pick.")
    max_side = getattr(args, "max_side", DEFAULT_MAX_SIDE)
    if max_side < 0:
        raise ValueError("--max-side must be 0 or a positive integer.")

    import mediapipe as mp

    cap = cv.VideoCapture(str(args.video))
    fps = cap.get(cv.CAP_PROP_FPS)
    if not cap.isOpened() or not 0 < fps < 1000:
        raise ValueError("Cannot read video or frame rate")
    prefix = str(args.out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    make_overlay = not (getattr(args, "no_overlay", False) or getattr(args, "jsonl_only", False))
    movie = Path(prefix + ".mp4")
    saved = Path(prefix + ".calibration.json")
    outputs = [Path(prefix + ".jsonl")] + ([movie] if make_overlay else [])
    if args.pick:
        outputs.append(saved)
    if any(
        path.resolve() == args.video.resolve()
        or (args.calibration and path.resolve() == args.calibration.resolve())
        for path in outputs
    ):
        raise ValueError("Output conflicts with input")
    if args.pick:
        data = {"start_frame": getattr(args, "start_frame", 0), "auto_orient": True}
    else:
        data = json.loads(args.calibration.read_text())
    if data.get("auto_orient"):
        cap.set(cv.CAP_PROP_ORIENTATION_AUTO, 1)
    start_frame = data.get("start_frame", 0)
    start_time = data.get("time_s")
    if type(start_frame) is not int or start_frame < 0:
        raise ValueError("Use a nonnegative integer calibration frame.")
    ok, frame = cap.read()
    if not ok:
        cap.release()
        raise ValueError("No decoded frames")
    frame_h, frame_w = frame.shape[:2]
    frame_scale = min(1.0, max_side / max(frame_w, frame_h)) if max_side else 1.0
    resized_size = (
        max(1, round(frame_w * frame_scale)),
        max(1, round(frame_h * frame_scale)),
    )
    prev = writer = None
    prev_hands = ()
    if args.pick:
        if not 0 <= args.pick[0] < args.pick[1] <= MAX_FRET:
            raise ValueError("Pick two increasing wire numbers from 0 to 19")
        if start_frame:
            cap.set(cv.CAP_PROP_POS_FRAMES, start_frame)
            ok, selection = cap.read()
            if not ok:
                raise ValueError("No frame at calibration index.")
            cap.set(cv.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        data.update(calibrate(selection if start_frame else frame, args))
        saved.write_text(json.dumps(data, indent=2))
    calibration_quad = np.float32(data["corners"])
    if start_time is not None:
        # Editor clicks are in display-oriented video pixels. Refuse a
        # mismatched rotation instead of silently stretching a portrait shot.
        width, height = data["width"], data["height"]
        if min(width, height) <= 0 or not np.isclose(
            width / height, frame_w / frame_h, rtol=0.02
        ):
            raise ValueError("Video and calibration aspect ratios differ.")
        calibration_quad *= [frame_w / width, frame_h / height]
    first, last = data["frets"]
    count = last - first
    top = data.get("first_string")
    if (
        calibration_quad.shape != (4, 2)
        or not cv.isContourConvex(calibration_quad)
        or (calibration_quad < 0).any()
        or (calibration_quad > [frame_w, frame_h]).any()
        or not 0 <= first < last <= MAX_FRET
        or top not in (None, 1, 6)
    ):
        raise ValueError("Invalid calibration")
    # Calibration files use input pixels. Tracking uses the resized frame.
    calibration_quad *= frame_scale
    quad = calibration_quad
    expected_wires = grid(count)
    alignment_tolerance = 0.16 * wire_spacing(expected_wires)
    wire_history = deque(maxlen=5)
    tracker = Fingers()
    frames = boards = visible = candidates = strings = lost = 0
    last_time = -1
    # Match local manifest identities so the editor can reject unrelated hints.
    with args.video.open("rb") as source:
        checksum = hashlib.file_digest(source, "md5").hexdigest()
    model = mp.solutions.hands
    with model.Hands(
        max_num_hands=2, min_detection_confidence=0.3, min_tracking_confidence=0.45
    ) as detector, open(prefix + ".jsonl", "w") as out:
        start = time.perf_counter()
        try:
            while ok:
                if frame_scale < 1.0:
                    frame = cv.resize(frame, resized_size, interpolation=cv.INTER_AREA)
                t = cap.get(cv.CAP_PROP_POS_MSEC) / 1000
                if not np.isfinite(t) or t <= last_time:
                    t = max(frames / fps, last_time + 1 / fps)
                last_time = t
                h, w = frame.shape[:2]
                if make_overlay and writer is None:
                    writer = cv.VideoWriter(
                        str(movie), cv.VideoWriter_fourcc(*"mp4v"), fps, (w, h)
                    )
                    if not writer.isOpened():
                        raise RuntimeError("Cannot create MP4")
                record = dict(
                    frame=frames, time_s=t, mode="unknown", wires=[], strings=[]
                )
                if frames == 0:
                    record["source_checksum"] = checksum
                # Prefer decoder presentation times over an assumed constant FPS.
                before_timestamp = start_time is not None and t + 0.5 / fps < start_time
                if frames < start_frame or before_timestamp:
                    # Keep the original timeline but do not backfill a later
                    # calibration across camera movement or a cut.
                    _, fingers, _ = tracker.update([], None, first, top, t, (w, h))
                    record.update(landmarks=None, fingers=fingers, hand_fret_range=None)
                    out.write(json.dumps(record, allow_nan=False) + "\n")
                    if writer is not None:
                        label(frame, (10, 20), f"{t:.3f}s  before calibration")
                        writer.write(frame)
                    frames += 1
                    ok, frame = cap.read()
                    continue
                gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
                tracked = False
                if prev is not None:
                    updated = motion(prev, gray, quad, prev_hands)
                    # Always match from the last trusted image. After a gap,
                    # require wire and string evidence before resuming.
                    if updated is not None and lost:
                        check, _ = geometry(gray, updated, count)
                        if not anchored(check) or sum(check[4]) < 3:
                            updated = None
                    if updated is None:
                        lost += 1
                        wire_history.clear()
                    else:
                        quad, lost = updated, 0
                        tracked = True
                if not lost:
                    prev = gray
                record["tracking_lost"] = bool(lost)
                hand_frame = frame
                offset_x = offset_y = 0
                crop_w, crop_h = w, h
                x0, y0, x1, y1 = neck_crop(quad, w, h)
                if x0 < x1 and y0 < y1:
                    hand_frame = frame[y0:y1, x0:x1]
                    offset_x, offset_y = x0, y0
                    crop_h, crop_w = hand_frame.shape[:2]
                    longest = max(crop_w, crop_h)
                    if longest < 900:
                        scale = 900 / longest
                        hand_frame = cv.resize(
                            hand_frame,
                            (round(crop_w * scale), round(crop_h * scale)),
                            interpolation=cv.INTER_LINEAR,
                        )
                result = detector.process(cv.cvtColor(hand_frame, cv.COLOR_BGR2RGB))
                hands = [
                    np.float32(
                        [
                            (offset_x + p.x * crop_w, offset_y + p.y * crop_h)
                            for p in hand.landmark
                        ]
                    )
                    for hand in result.multi_hand_landmarks or []
                ]
                if not lost:
                    prev_hands = hands
                board = None
                if not lost:
                    board, observed = geometry(gray, quad, count, hands)
                    if tracked and frames % 10 == 0:
                        # Use raw peaks and the formula grid for quad feedback.
                        aligned = align_wires(
                            quad, board[0], expected_wires, observed, hands
                        )
                        if aligned is not None:
                            candidate, _ = geometry(gray, aligned, count, hands)
                            # The wider assignment window is for detection.
                            # Judge quad alignment by close matches to the grid.
                            close_before = np.asarray(board[2]) & (
                                abs(board[1] - expected_wires) < alignment_tolerance
                            )
                            close_after = np.asarray(candidate[2]) & (
                                abs(candidate[1] - expected_wires) < alignment_tolerance
                            )
                            wire_gain = close_after.sum() > close_before.sum()
                            string_support = sum(candidate[4])
                            if wire_gain and string_support >= max(
                                3, sum(board[4]) - 1
                            ):
                                quad, board = aligned, candidate
                                # History uses the previous rectified coordinate system.
                                wire_history.clear()
                    mat, xs, matched, rows, found = board
                    if anchored(board):
                        wire_history.append(xs)
                    else:
                        wire_history.clear()
                    if wire_history:
                        xs = np.median(np.stack(wire_history), axis=0)
                        board = mat, xs, matched, rows, found
                    back = np.linalg.inv(mat)
                    record.update(mode="manual", corners=quad.tolist())
                    boards += 1
                    for i, x in enumerate(xs):
                        line = project(back, [[x, 0], [x, H]])
                        record["wires"].append(
                            dict(
                                line=line.tolist(),
                                supported=matched[i],
                                number=first + i,
                            )
                        )
                    for j, y in enumerate(rows):
                        line = project(back, [[0, y], [W, y]])
                        record["strings"].append(
                            dict(
                                line=line.tolist(),
                                supported=found[j],
                                number=(
                                    None if not top else (j + 1 if top == 1 else 6 - j)
                                ),
                            )
                        )
                points, predictions, hand_fret_range = tracker.update(
                    hands, board, first, top, t, (w, h)
                )
                record.update(
                    landmarks=None if points is None else points.tolist(),
                    fingers=predictions,
                    hand_fret_range=hand_fret_range,
                )
                visible += points is not None
                candidates += sum("relative_fret" in p for p in predictions.values())
                strings += sum(p["string"] is not None for p in predictions.values())
                out.write(json.dumps(record, allow_nan=False) + "\n")
                if writer is not None:
                    overlay(frame, record, model.HAND_CONNECTIONS)
                    writer.write(frame)
                frames += 1
                ok, frame = cap.read()
            if frames <= start_frame or (
                start_time is not None and last_time + 0.5 / fps < start_time
            ):
                raise ValueError("No frame at calibration index.")
        finally:
            cap.release()
            if writer is not None:
                writer.release()
        print(
            dict(
                frames=frames,
                board_frames=boards,
                hand_frames=visible,
                candidate_fingers=candidates,
                string_candidates=strings,
                fps=round(frames / (time.perf_counter() - start), 2),
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--calibration", type=Path, help="Saved four-corner JSON")
    group.add_argument(
        "--pick",
        nargs=2,
        type=int,
        metavar=("FIRST", "LAST"),
        help="Click endpoints of two known wires on the calibration frame",
    )
    parser.add_argument("--start-frame", type=int, default=0, help="Calibration frame for --pick, zero-based")
    parser.add_argument("--out", type=Path, default=Path("out/vision"))
    parser.add_argument("--no-overlay", "--jsonl-only", action="store_true", help="Write JSONL without an annotated MP4")
    parser.add_argument(
        "--max-side",
        type=int,
        default=DEFAULT_MAX_SIDE,
        help=f"Maximum processing dimension in pixels (default: {DEFAULT_MAX_SIDE}, 0 disables resizing)",
    )
    run(parser.parse_args())
