"""Run the optional tracker in its own environment for one editor request."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock

from tabthat.vision.calibration import wire_bounds

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / '.venv-vision' / 'bin' / 'python'
TIMEOUT_S = 360
_worker = Lock()


def is_available():
    """The worker checks native dependencies and graphics support when invoked."""
    return PYTHON.is_file() and os.access(PYTHON, os.X_OK)


def _calibration(raw):
    """Whitelist the editor's display coordinates and reject degenerate picks."""
    if len(raw) > 4096:
        raise ValueError
    data = json.loads(raw)
    w, h = data['width'], data['height']
    t = data['time_s']
    wire_bounds(data)
    top = data.get('first_string', 6)
    if not (all(type(v) is int for v in (w, h, top))
            and w > 0 and h > 0 and top in (1, 6)
            and type(t) in (int, float) and 0 <= t <= 120):
        raise ValueError
    corners = data['corners']
    if not isinstance(corners, list) or len(corners) != 4:
        raise ValueError
    for x, y in corners:
        if not (type(x) in (int, float) and type(y) in (int, float)
                and 0 <= x <= w and 0 <= y <= h):
            raise ValueError
    # All turns must have the same orientation. Allow either handedness.
    turns = []
    for i, (x, y) in enumerate(corners):
        a, b = corners[i-1]
        c, d = corners[i-2]
        turns.append((x-a)*(b-d) - (y-b)*(a-c))
    if not (min(turns) > 0 or max(turns) < 0):
        raise ValueError
    result = dict(width=w, height=h, time_s=t, corners=corners, frets=data['frets'],
                  first_string=top, auto_orient=True)
    if 'calibration_mode' in data:
        result['calibration_mode'] = data['calibration_mode']
    return result


def analyze_video(source: Path, calibration: str, *, video_offset=0., workspace: Path | None = None
                  ) -> tuple[Path | None, str | None]:
    """Process a validated upload in its request TemporaryDirectory.

    The caller owns the temporary workspace (defaults to the upload's temporary
    parent), including the returned JSONL. Intermediate files disappear on exit.
    """
    if source.suffix.lower() not in ('.mov', '.mp4'):
        return None, 'Audio only. Vision requires an MP4 or MOV recording.'
    if not is_available():
        return None, 'Audio only. Install the optional vision environment in docs/VISION.md.'
    try:
        data = _calibration(calibration)
        data['time_s'] = max(0., data['time_s'] - video_offset)
    except (KeyError, TypeError, ValueError, RecursionError):
        return None, 'Audio only. Check the fret numbers and four calibration points.'
    if not _worker.acquire(blocking=False):
        return None, 'Audio only. Another recording is using the vision worker.'
    try:
        with TemporaryDirectory(dir=workspace or source.parent) as folder:
            task = Path(folder).absolute()
            params = task / 'calibration.json'
            params.write_text(json.dumps(data))
            subprocess.run([
                str(PYTHON), '-m', 'tabthat.vision.tracker', str(source.absolute()),
                '--calibration', str(params), '--out', str(task / 'analysis'), '--no-overlay',
            ], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=TIMEOUT_S, check=True)
            output = task / 'analysis.jsonl'
            if not output.stat().st_size:
                raise ValueError('Empty tracker output')
            return output.rename(task.with_suffix('.jsonl')), None
    except subprocess.TimeoutExpired:
        return None, 'Audio only. Hand tracking timed out. Try a shorter clip.'
    except (OSError, ValueError, subprocess.CalledProcessError):
        return None, 'Audio only. Vision failed. Check the calibration and vision setup.'
    finally:
        _worker.release()
