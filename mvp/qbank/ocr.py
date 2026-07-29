"""OCR behind an interface, so the engine is a swappable decision.

Both backends return the same shape:
    [TextBox(text, x0, y0, x1, y1, conf), ...]  in reading order

PaddleOCR (PP-OCRv5) is the production choice. Tesseract is here so the rest
of the pipeline can be developed and tested without the heavy dependency, and
so the two can be compared on the same pages.
"""
from dataclasses import dataclass, asdict
from typing import List
import os


@dataclass
class TextBox:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0

    @property
    def cx(self): return (self.x0 + self.x1) / 2

    @property
    def cy(self): return (self.y0 + self.y1) / 2

    @property
    def h(self): return self.y1 - self.y0

    @property
    def w(self): return self.x1 - self.x0

    def dict(self): return asdict(self)


class OCREngine:
    name = "base"

    def read(self, image_path: str) -> List[TextBox]:
        raise NotImplementedError


class TesseractEngine(OCREngine):
    name = "tesseract"

    def __init__(self, psm: int = 6):
        self.psm = psm

    def read(self, image_path: str) -> List[TextBox]:
        import pytesseract
        from PIL import Image
        cfg = f"--psm {self.psm} -c preserve_interword_spaces=1"
        data = pytesseract.image_to_data(
            Image.open(image_path), config=cfg,
            output_type=pytesseract.Output.DICT,
        )
        out = []
        for i, txt in enumerate(data["text"]):
            if not txt or not txt.strip():
                continue
            conf = float(data["conf"][i])
            if conf < 0:
                continue
            x, y, w, h = (data["left"][i], data["top"][i],
                          data["width"][i], data["height"][i])
            out.append(TextBox(txt, x, y, x + w, y + h, conf / 100.0))
        return out


class PaddleEngine(OCREngine):
    name = "paddle"
    _ocr = None

    def _engine(self):
        if PaddleEngine._ocr is None:
            from paddleocr import PaddleOCR
            PaddleEngine._ocr = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                lang="en",
            )
        return PaddleEngine._ocr

    def read(self, image_path: str) -> List[TextBox]:
        res = self._engine().predict(image_path)
        out = []
        for page in res:
            d = page if isinstance(page, dict) else getattr(page, "res", page)
            polys = d.get("rec_polys", d.get("dt_polys", []))
            texts = d.get("rec_texts", [])
            scores = d.get("rec_scores", [1.0] * len(texts))
            for poly, txt, sc in zip(polys, texts, scores):
                xs = [float(p[0]) for p in poly]
                ys = [float(p[1]) for p in poly]
                if txt and txt.strip():
                    out.append(TextBox(txt, min(xs), min(ys), max(xs), max(ys), float(sc)))
        return out


class RapidEngine(OCREngine):
    """PP-OCR weights shipped as ONNX inside the wheel.

    Same model family as PaddleOCR PP-OCRv4/v5, but the weights are bundled,
    so it needs no model download at first run and no paddle runtime. Useful
    when the machine is offline or locked down; on a GPU box prefer PaddleEngine.
    """
    name = "rapidocr"
    _ocr = None

    def _engine(self):
        if RapidEngine._ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            RapidEngine._ocr = RapidOCR()
        return RapidEngine._ocr

    def read(self, image_path: str) -> List[TextBox]:
        res, _ = self._engine()(image_path)
        out = []
        for poly, txt, score in (res or []):
            xs = [float(p[0]) for p in poly]
            ys = [float(p[1]) for p in poly]
            if txt and txt.strip():
                out.append(TextBox(txt, min(xs), min(ys), max(xs), max(ys), float(score)))
        return out


_ENGINES = {
    "tesseract": TesseractEngine,
    "paddle": PaddleEngine,
    "rapidocr": RapidEngine,
}


def get_engine(name: str = None) -> OCREngine:
    name = (name or os.environ.get("QBANK_OCR", "rapidocr")).lower()
    return _ENGINES.get(name, RapidEngine)()
