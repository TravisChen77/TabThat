"""Standalone monocular guitar tracker. See VISION.md for coordinate conventions."""

import argparse
import json
import time
from pathlib import Path

import cv2 as cv
import numpy as np

W, H = 900, 120
MIN_CUTOFF = 1.0
BETA = 0.05
RECT = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
TIPS = dict(index=8, middle=12, ring=16, pinky=20)


def project(matrix, points):
    return cv.perspectiveTransform(np.float32(points).reshape(-1, 1, 2), matrix)[:, 0]


def grid(count):
    distances = 1 - 2 ** (-np.arange(count + 1) / 12)
    return W * distances / distances[-1]


def peaks(strip):
    # Vertical edge support along each column, robust to crossings with strings.
    grad = np.abs(cv.Sobel(strip, cv.CV_32F, 1, 0))
    score = cv.GaussianBlur((grad > 38).mean(axis=0)[None], (7, 1), 1.4)[0]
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


def geometry(gray, quad, count):
    matrix = cv.getPerspectiveTransform(quad, RECT)
    strip = cv.warpPerspective(gray, matrix, (W, H))
    observed = peaks(strip)
    xs = grid(count)
    matched = []
    for i, x in enumerate(xs):
        near = observed[abs(observed - x) < 0.16 * np.diff(xs)[min(i, count - 1)]]
        matched.append(bool(len(near)))
        if len(near) and 0 < i < count:
            xs[i] += 0.5 * (near[np.argmin(abs(near - x))] - x)
    strength = (abs(cv.Sobel(strip, cv.CV_32F, 0, 1)) > 45).mean(axis=1)
    rows = np.linspace(9, H - 9, 6)
    found = []
    for i, y in enumerate(rows.astype(int)):
        k = y - 6 + strength[y - 6 : y + 7].argmax()
        found.append(bool(strength[k] > 0.27))
        if found[-1]:
            rows[i] = k
    return matrix, xs, matched, rows, found


class Fingers:
    def __init__(self):
        self.previous = None
        self.previous_raw = None
        self.velocity = None
        self.last = -1

    def update(self, hands, board, first, top, t):
        points = None
        if hands:

            def cost(hand):
                uv = project(board[0], hand[list(TIPS.values())])
                return np.median(np.linalg.norm((uv - [W / 2, H / 2]) / [W, H], axis=1))

            if board is not None:
                points = min(hands, key=cost)
            elif self.previous is not None:
                points = min(
                    hands, key=lambda hand: np.linalg.norm(hand[0] - self.previous[0])
                )
            else:
                points = hands[0]
        old = self.previous if t - self.last <= 0.15 else None
        dt = max(0.001, t - self.last)
        if points is not None:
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
        output = {}
        for name, tip in TIPS.items():
            pred = output[name] = dict(
                xy=None,
                visible=points is not None,
                fret=None,
                string=None,
                confidence=0.0,
                contact="unknown",
            )
            if points is None:
                continue
            pred["xy"] = points[tip].tolist()
            if board is None:
                continue
            mat, xs, matched, rows, found = board
            (x, y), joint = project(mat, points[[tip, tip - 1]])
            pred["uv"] = [float(x / W), float(y / H)]
            i = int(np.searchsorted(xs, x))
            if not 0 < i < len(xs) or not 0 <= y <= H or old is None:
                continue
            phase = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            j = int(abs(rows - y).argmin())
            distance = abs(rows[j] - y)
            speed = np.linalg.norm(project(mat, [old[tip]])[0] - [x, y]) / dt / H
            orientation = abs(y - joint[1]) / (1 + np.linalg.norm(joint - [x, y]))
            if (
                not 0.1 < phase < 0.93
                or speed > 2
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
            reliability = (
                0.45 + 0.2 * orientation + 0.15 * matched[i] + 0.1 * found[j]
            ) / (1 + 0.4 * speed)
            pred["confidence"] = round(float(reliability * (1 - distance / 24)), 3)
        return points, output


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


def overlay(frame, record, connections):
    width = max(3, round(frame.shape[1] / 300))
    border_width = width + max(4, width // 2)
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


def calibrate(cap, args):
    ok, frame = cap.read()
    if not ok:
        raise ValueError("Cannot read calibration frame")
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

    import mediapipe as mp

    cap = cv.VideoCapture(str(args.video))
    fps = cap.get(cv.CAP_PROP_FPS)
    if not cap.isOpened() or not 0 < fps < 1000:
        raise ValueError("Cannot read video or frame rate")
    prefix = str(args.out)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    movie = Path(prefix + ".mp4")
    saved = Path(prefix + ".calibration.json")
    outputs = [movie, Path(prefix + ".jsonl")] + ([saved] if args.pick else [])
    if any(
        path.resolve() == args.video.resolve()
        or (args.calibration and path.resolve() == args.calibration.resolve())
        for path in outputs
    ):
        raise ValueError("Output conflicts with input")
    prev = writer = None
    prev_hands = ()
    if args.pick:
        if not 0 <= args.pick[0] < args.pick[1] <= 36:
            raise ValueError("Pick two increasing wire numbers from 0 to 36")
        data = calibrate(cap, args)
        cap.release()
        cap = cv.VideoCapture(str(args.video))
        saved.write_text(json.dumps(data, indent=2))
    else:
        data = json.loads(args.calibration.read_text())
    calibration_quad = np.float32(data["corners"])
    first, last = data["frets"]
    count = last - first
    top = data.get("first_string")
    if (
        calibration_quad.shape != (4, 2)
        or not cv.isContourConvex(calibration_quad)
        or not 0 <= first < last <= 36
        or top not in (None, 1, 6)
    ):
        raise ValueError("Invalid calibration")
    quad = calibration_quad
    tracker = Fingers()
    frames = boards = visible = candidates = strings = lost = 0
    last_time = -1
    model = mp.solutions.hands
    with model.Hands(
        max_num_hands=2, min_detection_confidence=0.3, min_tracking_confidence=0.45
    ) as detector, open(prefix + ".jsonl", "w") as out:
        start = time.perf_counter()
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                t = cap.get(cv.CAP_PROP_POS_MSEC) / 1000
                if not np.isfinite(t) or t <= last_time:
                    t = max(frames / fps, last_time + 1 / fps)
                last_time = t
                h, w = frame.shape[:2]
                if writer is None:
                    writer = cv.VideoWriter(
                        str(movie), cv.VideoWriter_fourcc(*"mp4v"), fps, (w, h)
                    )
                    if not writer.isOpened():
                        raise RuntimeError("Cannot create MP4")
                gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
                if prev is not None:
                    updated = motion(prev, gray, quad, prev_hands)
                    if updated is None:
                        lost += 1
                        if lost > 4:
                            quad, lost = calibration_quad, 0
                    else:
                        quad, lost = updated, 0
                prev = gray
                board = None
                record = dict(
                    frame=frames, time_s=t, mode="unknown", wires=[], strings=[]
                )
                if not lost:
                    board = geometry(gray, quad, count)
                    mat, xs, matched, rows, found = board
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
                hand_frame = frame
                offset_x = offset_y = 0
                crop_w, crop_h = w, h
                low, high = quad.min(axis=0), quad.max(axis=0)
                pad = 0.2 * (high - low)  # Expand each dimension by 40%.
                x0, y0 = np.maximum(0, np.floor(low - pad)).astype(int)
                x1, y1 = np.minimum([w, h], np.ceil(high + pad)).astype(int)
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
                prev_hands = hands
                points, predictions = tracker.update(hands, board, first, top, t)
                record.update(
                    landmarks=None if points is None else points.tolist(),
                    fingers=predictions,
                )
                visible += points is not None
                candidates += sum("relative_fret" in p for p in predictions.values())
                strings += sum(p["string"] is not None for p in predictions.values())
                out.write(json.dumps(record, allow_nan=False) + "\n")
                overlay(frame, record, model.HAND_CONNECTIONS)
                writer.write(frame)
                frames += 1
        finally:
            cap.release()
            if writer is not None:
                writer.release()
        if not frames:
            raise ValueError("No decoded frames")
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
        help="Click endpoints of two known wires on frame zero",
    )
    parser.add_argument("--out", type=Path, default=Path("out/vision"))
    run(parser.parse_args())
