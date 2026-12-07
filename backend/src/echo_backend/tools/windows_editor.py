"""Address a focused native Windows editor even after the HUD takes focus."""

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

import win32gui
import win32process


def _user32() -> ctypes.CDLL:
    if sys.platform != "win32":
        raise OSError("Native editor access requires Windows.")
    return ctypes.windll.user32


class ThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        *(
            (name, wintypes.HWND)
            for name in ("active", "focus", "capture", "menu", "move", "caret")
        ),
        ("rect", wintypes.RECT),
    ]


@dataclass(frozen=True)
class Editor:
    window: int
    control: int
    pid: int
    span: tuple[int, int]

    def validate(self) -> None:
        if (
            not win32gui.IsWindow(self.control)
            or win32gui.GetAncestor(self.control, 2) != self.window
            or win32process.GetWindowThreadProcessId(self.control)[1] != self.pid
            or win32gui.GetWindowLong(self.control, -16) & 0x20  # ES_PASSWORD
        ):
            raise ValueError("The original editor is unavailable.")
        if selection_span(self.control) != self.span:
            raise ValueError("The selection changed. Select the text again and repeat the request.")

    def replace(self, text: str) -> None:
        self.validate()
        if win32gui.GetWindowLong(self.control, -16) & 0x800:  # ES_READONLY
            raise ValueError("The selected editor is read-only.")
        buffer = ctypes.create_unicode_buffer(text.replace("\r\n", "\n").replace("\n", "\r\n"))
        result = ctypes.c_size_t()
        # EM_REPLACESEL targets this specific Edit/RichEdit control and supports Undo.
        if not _user32().SendMessageTimeoutW(
            wintypes.HWND(self.control),
            0xC2,
            1,
            ctypes.byref(buffer),
            2,
            1500,
            ctypes.byref(result),
        ):
            raise ValueError("The original editor did not accept the replacement.")


def selection_span(control: int) -> tuple[int, int]:
    # EM_GETSEL returns offsets without reading editor text or touching the clipboard.
    start, end = wintypes.DWORD(), wintypes.DWORD()
    result = ctypes.c_size_t()
    if not _user32().SendMessageTimeoutW(
        wintypes.HWND(control),
        0xB0,
        ctypes.byref(start),
        ctypes.byref(end),
        2,
        150,
        ctypes.byref(result),
    ):
        raise ValueError("The original selection could not be verified.")
    return start.value, end.value


def focused_editor(window: int) -> Editor | None:
    thread, pid = win32process.GetWindowThreadProcessId(window)
    info = ThreadInfo()
    info.size = ctypes.sizeof(info)
    if not _user32().GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.focus:
        return None
    name = win32gui.GetClassName(info.focus).casefold()
    if name != "edit" and not name.startswith("richedit"):
        return None
    if win32gui.GetWindowLong(info.focus, -16) & 0x20:
        return None
    span = selection_span(info.focus)
    if span[0] >= span[1]:
        return None
    editor = Editor(window, info.focus, pid, span)
    editor.validate()
    return editor
