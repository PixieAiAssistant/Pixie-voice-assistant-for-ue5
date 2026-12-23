"""Windows UI Automation and Windows OCR called straight through COM (ctypes): no extra packages, no helper process.

A PowerShell call per lookup costs 0.5-1 s of process start alone; in-process COM answers in tens of milliseconds.
Method numbers are vtable slots taken from the Windows SDK 10.0.26100 headers (COM interfaces never change them).

Everything here must run in a thread that called `com_thread()` (multithreaded apartment). Pointers are wrapped in `Ref`,
which releases them. Pure standard library.
"""

from __future__ import annotations

import ctypes
import time
import uuid
from ctypes import POINTER, byref, c_float, c_int, c_ubyte, c_uint32, c_void_p, wintypes

HRESULT = ctypes.c_long


class ComError(OSError):
    pass


class GUID(ctypes.Structure):
    _fields_ = [("bytes", c_ubyte * 16)]

    def __init__(self, text: str) -> None:
        super().__init__((c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("value", ctypes.c_longlong), ("extra", ctypes.c_longlong)]


class RectF(ctypes.Structure):
    _fields_ = [("x", c_float), ("y", c_float), ("w", c_float), ("h", c_float)]


_PROTOTYPES: dict[tuple, object] = {}


def _method(ptr: int, index: int, argtypes: tuple):
    table = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
    proto = _PROTOTYPES.get(argtypes)
    if proto is None:
        proto = _PROTOTYPES[argtypes] = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *argtypes)
    return proto(table[index])


class Ref:
    """An owned COM pointer."""
    __slots__ = ("ptr",)

    def __init__(self, ptr) -> None:
        self.ptr = int(getattr(ptr, "value", ptr) or 0)

    def __bool__(self) -> bool:
        return bool(self.ptr)

    def __del__(self) -> None:
        ptr, self.ptr = self.ptr, 0
        if ptr:
            try:
                _method(ptr, 2, ())(ptr)
            except Exception:
                pass

    def call(self, index: int, *args, types: tuple = ()) -> None:
        if not self.ptr:
            raise ComError("null COM pointer")
        hr = _method(self.ptr, index, types)(self.ptr, *args)
        if hr < 0:
            raise ComError(f"0x{hr & 0xFFFFFFFF:08X}")

    def out(self, index: int, kind, *args, types: tuple = ()):
        """Calls a method whose last argument is an out value and returns it (Ref for pointers)."""
        value = kind()
        self.call(index, *args, byref(value), types=types + (POINTER(kind),))
        return Ref(value) if kind is c_void_p else value.value if hasattr(value, "value") else value

    def text(self, index: int) -> str:
        """A BSTR property."""
        value = c_void_p()
        self.call(index, byref(value), types=(POINTER(c_void_p),))
        if not value.value:
            return ""
        try:
            return ctypes.wstring_at(value.value)
        finally:
            ctypes.windll.oleaut32.SysFreeString(value)

    def query(self, iid: str) -> "Ref":
        guid = GUID(iid)
        return self.out(0, c_void_p, byref(guid), types=(POINTER(GUID),))


def com_thread() -> None:
    ctypes.windll.ole32.CoInitializeEx(None, 0)       # COINIT_MULTITHREADED: UIA's advice for a non-UI thread


def create(clsid: str, iid: str) -> Ref:
    value = c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(byref(GUID(clsid)), None, 1, byref(GUID(iid)), byref(value))
    if hr < 0:
        raise ComError(f"0x{hr & 0xFFFFFFFF:08X}")
    return Ref(value)


# ------------------------------------------------------------------------------------------------ UI Automation
PROP_RECT, PROP_TYPE, PROP_NAME, PROP_ENABLED = 30001, 30003, 30005, 30010
PROP_AUTOID, PROP_HELP, PROP_PASSWORD, PROP_OFFSCREEN = 30011, 30013, 30019, 30022
CONTROL_TYPES = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "field", 50005: "link", 50006: "image",
                 50007: "item", 50011: "menu item", 50013: "radio", 50015: "slider", 50016: "spinner", 50019: "tab",
                 50020: "text", 50024: "tree item", 50025: "custom", 50026: "group", 50029: "item", 50030: "document",
                 50031: "button", 50035: "column"}
P_INVOKE, P_VALUE, P_RANGE, P_EXPAND, P_SELECT = 10000, 10002, 10003, 10005, 10010
P_TOGGLE, P_SCROLL_ITEM, P_LEGACY = 10015, 10017, 10018
_PATTERN_IID = {P_INVOKE: "fb377fbe-8ea6-46d5-9c73-6499642d3059", P_VALUE: "a94cd8b1-0844-4cd6-9d2d-640537ab39e9",
                P_RANGE: "59213f4f-7346-49e5-b120-80555987a148",
                P_EXPAND: "619be086-1f4e-4ee4-bafa-210128738730", P_SELECT: "a8efa66a-0fda-421a-9194-38021f3578ea",
                P_TOGGLE: "94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70", P_SCROLL_ITEM: "b488300f-d015-4f19-9c29-bb595e3645ef",
                P_LEGACY: "828055ad-355b-4435-86d5-3b51c14a9b1b"}


class UiElement:
    """One control of a window as it was when the window was read (`ref` is the live element)."""
    __slots__ = ("ref", "name", "kind", "rect", "enabled", "password", "auto_id", "help")

    def __init__(self, ref: Ref) -> None:
        self.ref = ref
        self.name = " ".join(ref.text(55).split())
        self.kind = CONTROL_TYPES.get(ref.out(53, c_int), "other")
        r = ref.out(75, wintypes.RECT)
        self.rect = (r.left, r.top, r.right, r.bottom)
        self.enabled = bool(ref.out(60, wintypes.BOOL))
        self.password = bool(ref.out(67, wintypes.BOOL))
        self.auto_id = ref.text(61)
        self.help = " ".join(ref.text(63).split())

    # live state, read again right before acting
    def now(self) -> tuple[str, tuple[int, int, int, int], bool]:
        r = self.ref.out(43, wintypes.RECT)
        return (" ".join(self.ref.text(23).split()), (r.left, r.top, r.right, r.bottom),
                bool(self.ref.out(28, wintypes.BOOL)))

    def pattern(self, pattern_id: int) -> Ref | None:
        try:
            raw = self.ref.out(16, c_void_p, pattern_id, types=(c_int,))
            return raw.query(_PATTERN_IID[pattern_id]) if raw else None
        except ComError:
            return None

    def focus(self) -> bool:
        try:
            self.ref.call(3)
            return True
        except ComError:
            return False

    def focused(self) -> bool:
        try:
            return bool(self.ref.out(26, wintypes.BOOL))
        except ComError:
            return False

    def range(self) -> tuple[float, float, float] | None:
        """(value, minimum, maximum) of a slider."""
        pattern = self.pattern(P_RANGE)
        if not pattern:
            return None
        try:
            value, top, bottom = (pattern.out(slot, ctypes.c_double) for slot in (4, 6, 7))
        except ComError:
            return None
        return (value, bottom, top) if top > bottom else None

    def state(self) -> tuple:
        """What a click may change: toggle, selection, expansion."""
        found = []
        for pattern_id, slot in ((P_TOGGLE, 4), (P_SELECT, 6), (P_EXPAND, 5)):
            p = self.pattern(pattern_id)
            try:
                found.append(p.out(slot, c_int) if p else None)
            except ComError:
                found.append(None)
        return tuple(found)


class Automation:
    def __init__(self, timeout_ms: int = 1500) -> None:
        self.root = create("e22ad333-b25f-460c-83d0-0581107395c9", "30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")
        try:      # a hung program must not hold the search: Windows waits 20 s for it by default
            second = self.root.query("34723aff-0c9d-49d0-9896-7ab52df8cd8a")
            second.call(61, timeout_ms, types=(wintypes.DWORD,))
            second.call(63, timeout_ms, types=(wintypes.DWORD,))
        except ComError:
            pass
        cache = self.root.out(20, c_void_p)
        for prop in (PROP_RECT, PROP_TYPE, PROP_NAME, PROP_ENABLED, PROP_AUTOID, PROP_HELP, PROP_PASSWORD):
            cache.call(3, prop, types=(c_int,))
        self.cache = cache
        visible = self._property_is(PROP_OFFSCREEN, False)
        control = self.root.out(18, c_void_p)
        self.condition = self.root.out(25, c_void_p, control.ptr, visible.ptr, types=(c_void_p, c_void_p))

    def _property_is(self, prop: int, value: bool) -> Ref:
        variant = VARIANT(vt=11, value=0xFFFF if value else 0)       # VT_BOOL
        return self.root.out(23, c_void_p, prop, variant, types=(c_int, VARIANT))

    def elements(self, hwnd: int, limit: int = 3000) -> list[UiElement]:
        """Every visible control of the window in one cross-process call."""
        top = self.root.out(6, c_void_p, int(hwnd), types=(wintypes.HWND,))
        if not top:
            return []
        found = top.out(8, c_void_p, 4, self.condition.ptr, self.cache.ptr, types=(c_int, c_void_p, c_void_p))
        if not found:
            return []
        result = []
        for i in range(min(limit, found.out(3, c_int))):
            try:
                item = UiElement(found.out(4, c_void_p, i, types=(c_int,)))
            except ComError:
                continue
            if item.rect[2] > item.rect[0] and item.rect[3] > item.rect[1]:
                result.append(item)
        return result


# ------------------------------------------------------------------------------------------------ Windows OCR
class _HString:
    def __init__(self, text: str) -> None:
        self.handle = c_void_p()
        ctypes.windll.combase.WindowsCreateString(ctypes.c_wchar_p(text), len(text), byref(self.handle))

    def __del__(self) -> None:
        try:
            ctypes.windll.combase.WindowsDeleteString(self.handle)
        except Exception:
            pass


def _hstring(ref: Ref, index: int) -> str:
    value = c_void_p()
    ref.call(index, byref(value), types=(POINTER(c_void_p),))
    fn = ctypes.windll.combase.WindowsGetStringRawBuffer
    fn.restype, fn.argtypes = c_void_p, [c_void_p, POINTER(c_uint32)]
    size = c_uint32()
    raw = fn(value, byref(size))
    try:
        return ctypes.wstring_at(raw, size.value) if raw else ""
    finally:
        ctypes.windll.combase.WindowsDeleteString(value)


def _factory(name: str, iid: str) -> Ref:
    value = c_void_p()
    text = _HString(name)
    hr = ctypes.windll.combase.RoGetActivationFactory(text.handle, byref(GUID(iid)), byref(value))
    if hr < 0:
        raise ComError(f"{name}: 0x{hr & 0xFFFFFFFF:08X}")
    return Ref(value)


class Ocr:
    """The text recognition built into Windows 10/11, one engine per installed language."""

    def __init__(self) -> None:
        statics = _factory("Windows.Media.Ocr.OcrEngine", "5bffa85a-3384-3540-9940-699120d428a8")
        self.max_side = int(statics.out(6, c_uint32))
        self._buffers = _factory("Windows.Security.Cryptography.CryptographicBuffer",
                                 "320b7e22-3cb0-4cdf-8663-1d28910065eb")
        self._bitmaps = _factory("Windows.Graphics.Imaging.SoftwareBitmap", "df0385db-672f-4a9d-806e-c2442f343e86")
        languages = statics.out(7, c_void_p)
        self.engines: list[tuple[str, Ref]] = []
        for i in range(languages.out(7, c_uint32)):
            language = languages.out(6, c_void_p, i, types=(c_uint32,))
            engine = statics.out(9, c_void_p, language.ptr, types=(c_void_p,))
            if engine:
                self.engines.append((_hstring(language, 6), engine))
        # The non-Latin engines also read Latin text; the Latin ones read «Сохранить» as «CoxpaHHTb».
        self.engines.sort(key=lambda e: e[0].split("-")[0] in ("en", "de", "fr", "es", "it", "pl", "pt", "nl"))

    def lines(self, bgra: bytes, width: int, height: int, engine: Ref, timeout: float = 3.0):
        """[[(word, (x, y, w, h)), …] per line] in pixels of the picture."""
        data = (c_ubyte * len(bgra)).from_buffer_copy(bgra)
        buffer = self._buffers.out(9, c_void_p, len(bgra), data, types=(c_uint32, c_void_p))
        bitmap = self._bitmaps.out(9, c_void_p, buffer.ptr, 87, width, height, types=(c_void_p, c_int, c_int, c_int))
        operation = engine.out(6, c_void_p, bitmap.ptr, types=(c_void_p,))
        info = operation.query("00000036-0000-0000-c000-000000000046")
        deadline = time.monotonic() + timeout
        while info.out(7, c_int) == 0:
            if time.monotonic() > deadline:
                raise ComError("OCR timed out")
            time.sleep(0.004)
        result = operation.out(8, c_void_p)
        found = []
        lines = result.out(6, c_void_p)
        for i in range(lines.out(7, c_uint32)):
            words = lines.out(6, c_void_p, i, types=(c_uint32,)).out(6, c_void_p)
            line = []
            for j in range(words.out(7, c_uint32)):
                word = words.out(6, c_void_p, j, types=(c_uint32,))
                r = word.out(6, RectF)
                line.append((_hstring(word, 7), (r.x, r.y, r.w, r.h)))
            found.append(line)
        return found
