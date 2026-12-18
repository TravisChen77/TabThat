from functools import cache
from pathlib import Path


@cache
def model():
    import basic_pitch
    from basic_pitch.inference import Model
    return Model(Path(basic_pitch.__file__).parent / 'saved_models/icassp_2022/nmp.onnx')


def detect(wav):
    from basic_pitch.inference import predict
    _, _, events = predict(str(wav), model(), multiple_pitch_bends=False)
    return [dict(start=float(start), end=float(end), pitch=int(pitch),
                 confidence=float(conf)) for start, end, pitch, conf, _ in events]
