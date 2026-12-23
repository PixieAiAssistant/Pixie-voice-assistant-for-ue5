"""Finds the controls on a picture of a window: the detector of Microsoft OmniParser v3 (YOLOv9-E, MIT), run by ONNX Runtime.

The runtime is called through its C API with ctypes: neither PyTorch nor NumPy is shipped with Pixie. DirectML is tried
first (any DirectX 12 graphics card, also an integrated one), the processor is the fallback. Measured on a Radeon RX 580:
0.2-0.7 s per window; on a Ryzen 5 3600: about 1-2.4 s. That is why it is asked last, only for controls that have neither a
name for Windows nor a readable caption.

The files are downloaded by cursor_setup.py. The session is dropped after IDLE_UNLOAD seconds, so it takes no memory from a game or the editor
while nobody clicks.
"""

from __future__ import annotations

import array
import ctypes
import logging
import math
import os
import sys
import threading
import time
from ctypes import POINTER, byref, c_char_p, c_int, c_int64, c_size_t, c_void_p, c_wchar_p
from pathlib import Path

logger = logging.getLogger("pixie.cursor")

MODEL_FILE = "pixie-icon-detector.onnx"
RUNTIME_FILES = ("DirectML.dll", "onnxruntime.dll")
CONFIDENCE = 0.05            # OmniParser's own threshold: the detector is shy about small icons
IOU = 0.45
MAX_BOXES = 250
IDLE_UNLOAD = 90.0
STRIDES = (8, 16, 32)
_API_VERSION = 24
# Slots of OrtApi (onnxruntime_c_api.h 1.24.4). The table only grows, so they hold for later versions too.
_ERROR, _ENV, _SESSION, _RUN, _OPTIONS, _NO_PATTERN, _THREADS = 2, 3, 7, 9, 10, 17, 24
_TENSOR, _DATA, _COUNT, _SHAPE_INFO, _MEMORY = 49, 51, 64, 65, 69
_FREE_STATUS, _FREE_SESSION, _FREE_VALUE, _FREE_SHAPE, _FREE_OPTIONS = 93, 95, 96, 99, 100
_OUTPUTS = (b"cls8", b"box8", b"cls16", b"box16", b"cls32", b"box32")


def letterbox_size(width: int, height: int, limit: int) -> tuple[float, int, int, int, int]:
    """(scale, picture w, picture h, canvas w, canvas h): never enlarged, the canvas sides divide by 32."""
    scale = min(1.0, limit / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    return scale, w, h, max(64, math.ceil(w / 32) * 32), max(64, math.ceil(h / 32) * 32)


def decode(outputs, canvas_w: int, canvas_h: int, confidence: float = CONFIDENCE) -> list[tuple[float, tuple]]:
    """[(score, (l, t, r, b))] in canvas pixels, best first, overlaps removed. `outputs`: cls, box per stride (flat)."""
    limit = math.log(confidence / (1 - confidence))
    found = []
    for level, stride in enumerate(STRIDES):
        logits, box = outputs[level * 2], outputs[level * 2 + 1]
        gw, gh = canvas_w // stride, canvas_h // stride
        cells = gw * gh
        for i in range(cells):
            value = logits[i]
            if value > limit:
                cx, cy = i % gw + 0.5, i // gw + 0.5
                found.append((1 / (1 + math.exp(-value)),
                              ((cx - box[i]) * stride, (cy - box[cells + i]) * stride,
                               (cx + box[2 * cells + i]) * stride, (cy + box[3 * cells + i]) * stride)))
    found.sort(key=lambda f: -f[0])
    kept: list[tuple[float, tuple]] = []
    for score, b in found[:1500]:
        size = (b[2] - b[0]) * (b[3] - b[1])
        for _s, k in kept:
            w, h = min(b[2], k[2]) - max(b[0], k[0]), min(b[3], k[3]) - max(b[1], k[1])
            if w > 0 and h > 0 and w * h > IOU * (size + (k[2] - k[0]) * (k[3] - k[1]) - w * h):
                break
        else:
            kept.append((score, b))
            if len(kept) >= MAX_BOXES:
                break
    return kept


class IconDetector:
    """Not thread-safe by design: the cursor engine calls it from its one worker thread."""

    def __init__(self, folder: Path, clock=time.monotonic) -> None:
        self.folder = Path(folder)
        self._clock = clock
        self._lock = threading.RLock()
        self._api = self._env = self._session = None
        self._timer: threading.Timer | None = None
        self.device = ""
        self._used = 0.0

    def installed(self) -> bool:
        return all((self.folder / name).is_file() for name in (MODEL_FILE, *RUNTIME_FILES))

    # ---------------------------------------------------------------- C API
    def _call(self, slot: int, *args) -> None:
        status = ctypes.WINFUNCTYPE(c_void_p, *[type(a) if not isinstance(a, type(byref(c_int()))) else c_void_p
                                                for a in args])(self._api[slot])(*args)
        if status:
            text = ctypes.WINFUNCTYPE(c_char_p, c_void_p)(self._api[_ERROR])(status) or b""
            self._free(_FREE_STATUS, status)
            raise OSError(text.decode("utf-8", "replace")[:300])

    def _free(self, slot: int, handle) -> None:
        if handle:
            ctypes.WINFUNCTYPE(None, c_void_p)(self._api[slot])(handle)

    def _load_library(self):
        # DirectML first and by its full path: Windows has an older one of its own in System32.
        # The C++ runtime is bundled with Pixie (a clean Windows has none); loaded first, the next libraries find it.
        for name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll"):
            bundled = Path(getattr(sys, "_MEIPASS", "")) / name
            if getattr(sys, "_MEIPASS", "") and bundled.is_file():
                ctypes.WinDLL(str(bundled))
        ctypes.WinDLL(str(self.folder / RUNTIME_FILES[0]))
        library = ctypes.WinDLL(str(self.folder / RUNTIME_FILES[1]), winmode=0x8)
        library.OrtGetApiBase.restype = c_void_p
        base = ctypes.cast(library.OrtGetApiBase(), POINTER(c_void_p))
        table = ctypes.WINFUNCTYPE(c_void_p, ctypes.c_uint32)(base[0])(_API_VERSION)
        if not table:
            raise OSError("ONNX Runtime is too old")
        self._api = ctypes.cast(table, POINTER(c_void_p))
        env = c_void_p()
        self._call(_ENV, c_int(3), c_char_p(b"pixie"), byref(env))          # errors only
        self._env, self._library = env, library

    def _open(self, gpu: bool) -> None:
        options = c_void_p()
        self._call(_OPTIONS, byref(options))
        try:
            if gpu:
                self._call(_NO_PATTERN, options)                            # DirectML's requirement
                append = self._library.OrtSessionOptionsAppendExecutionProvider_DML
                append.restype, append.argtypes = c_void_p, [c_void_p, c_int]
                status = append(options, 0)
                if status:
                    self._free(_FREE_STATUS, status)
                    raise OSError("DirectML is not available")
            else:
                self._call(_THREADS, options, c_int(max(1, min(6, (os.cpu_count() or 2) // 2))))
            session = c_void_p()
            self._call(_SESSION, self._env, c_wchar_p(str(self.folder / MODEL_FILE)), options, byref(session))
            self._session, self.device = session, "gpu" if gpu else "cpu"
        finally:
            self._free(_FREE_OPTIONS, options)

    @property
    def _guard(self) -> Path:
        return self.folder / "gpu.busy"

    def prepare(self) -> bool:
        """Loads the model (1.5-2 s the first time). False: it cannot work here."""
        with self._lock:
            self._used = self._clock()
            if self._session:
                return True
            if not self.installed():
                return False
            try:
                if self._api is None:
                    self._load_library()
                # A graphics driver can take the whole process down. The mark left behind by such a crash means «use
                # the processor from now on».
                if not self._guard.exists():
                    try:
                        self._guard.write_text("", encoding="ascii")
                        self._open(True)
                        self._infer(bytes(64 * 64 * 3), 64, 64)
                        self._guard.unlink(missing_ok=True)
                    except OSError as exc:
                        logger.info("The icon detector runs on the processor: %s", exc)
                        self._close_session()
                        self._guard.unlink(missing_ok=True)
                if not self._session:
                    self._open(False)
                logger.info("Icon detector ready on the %s", self.device)
                self._schedule()
                return True
            except Exception as exc:
                logger.warning("The icon detector does not start: %s", exc)
                self._close_session()
                return False

    def _infer(self, rgb: bytes, width: int, height: int) -> list[array.array]:
        memory, tensor = c_void_p(), c_void_p()
        shape = (c_int64 * 4)(1, height, width, 3)
        data = ctypes.create_string_buffer(rgb, len(rgb))
        results = (c_void_p * len(_OUTPUTS))()
        self._call(_MEMORY, c_int(1), c_int(0), byref(memory))
        try:
            self._call(_TENSOR, memory, ctypes.cast(data, c_void_p), c_size_t(len(rgb)), ctypes.cast(shape, c_void_p),
                       c_size_t(4), c_int(2), byref(tensor))                # 2 = uint8
            self._call(_RUN, self._session, c_void_p(), byref((c_char_p * 1)(b"image")), byref((c_void_p * 1)(tensor)),
                       c_size_t(1), byref((c_char_p * len(_OUTPUTS))(*_OUTPUTS)), c_size_t(len(_OUTPUTS)),
                       byref(results))
            flat = []
            for value in results:
                handle, info, pointer, count = c_void_p(value), c_void_p(), c_void_p(), c_size_t()
                self._call(_SHAPE_INFO, handle, byref(info))
                try:
                    self._call(_COUNT, info, byref(count))
                finally:
                    self._free(_FREE_SHAPE, info)
                self._call(_DATA, handle, byref(pointer))
                numbers = array.array("f")
                numbers.frombytes(ctypes.string_at(pointer.value, count.value * 4))
                flat.append(numbers)
            return flat
        finally:
            for value in results:
                self._free(_FREE_VALUE, value)
            self._free(_FREE_VALUE, tensor)
            self._free(94, memory)

    # ---------------------------------------------------------------- use
    def find(self, image) -> list[tuple[float, tuple[int, int, int, int]]]:
        """Controls on a PIL RGB picture: [(score, (l, t, r, b))] in its pixels, best first; [] when it cannot work."""
        with self._lock:
            if not self.prepare():
                return []
            from PIL import Image
            scale, w, h, cw, ch = letterbox_size(image.width, image.height, 1280 if self.device == "gpu" else 960)
            canvas = Image.new("RGB", (cw, ch), (114, 114, 114))
            canvas.paste(image if scale == 1.0 else image.resize((w, h), Image.LANCZOS), (0, 0))
            guard = self.device == "gpu"
            try:
                if guard:
                    self._guard.write_text("", encoding="ascii")
                raw = self._infer(canvas.tobytes(), cw, ch)
            except OSError as exc:
                logger.warning("The icon detector failed on the %s: %s", self.device, exc)
                self._close_session()
                if guard:                     # the driver was reset, no video memory left…: the processor next time
                    return self._retry_on_cpu(image)
                return []
            finally:
                if guard:
                    self._guard.unlink(missing_ok=True)
            self._used = self._clock()
        result = []
        for score, (left, top, right, bottom) in decode(raw, cw, ch):
            box = (max(0, round(left / scale)), max(0, round(top / scale)),
                   min(image.width, round(right / scale)), min(image.height, round(bottom / scale)))
            if box[2] - box[0] >= 4 and box[3] - box[1] >= 4:
                result.append((score, box))
        return result

    def _retry_on_cpu(self, image):
        try:
            self._open(False)
            self._schedule()
        except OSError as exc:
            logger.warning("The icon detector does not start on the processor: %s", exc)
            return []
        return self.find(image)

    def _close_session(self) -> None:
        session, self._session = self._session, None
        if session:
            self._free(_FREE_SESSION, session)

    def _schedule(self) -> None:
        self._timer = threading.Timer(IDLE_UNLOAD, self._maybe_unload)
        self._timer.daemon = True
        self._timer.start()

    def _maybe_unload(self) -> None:
        with self._lock:
            if self._clock() - self._used >= IDLE_UNLOAD - 1:
                self._close_session()
            elif self._session:
                self._schedule()
