"""On-demand local diagnostics. Probe access without reading screen, clipboard or audio content."""

import os
import shutil
import sys
from contextlib import suppress


def diagnostics() -> str:
    system = sys.platform
    gui = system == "win32" or system == "darwin" or bool(os.environ.get("DISPLAY"))
    wayland = bool(os.environ.get("WAYLAND_DISPLAY")) and system.startswith("linux")
    capture = "Request an approved monitor capture to verify access."
    if system == "darwin":
        import ctypes

        try:
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            if not cg.CGPreflightScreenCaptureAccess():
                capture = "Screen Recording permission unavailable. Provide a document or text."
        except (AttributeError, OSError):
            capture = "Screen permission unknown. Provide a document or text."
    if not gui or wayland:
        capture = "Restricted desktop session. Provide a document or text."
    audio = "Unavailable. Use typed controls."
    with suppress(Exception):
        import sounddevice as sd

        device = sd.query_devices(kind="input")
        if device["max_input_channels"] > 0:
            audio = "Input device detected. Permission and room quality require a voice check."
    opener = system == "win32" or bool(shutil.which("open" if system == "darwin" else "xdg-open"))
    return "\n".join(
        [
            f"Platform: {system}",
            f"Microphone: {audio}",
            f"Screen: {capture}",
            "Selection: "
            + (
                "supported Windows text controls; paste text for other editors."
                if system == "win32"
                else "paste selected text in the HUD."
            ),
            "Window layout: "
            + (
                "available for supported desktop windows; review restore results."
                if gui and not wayland
                else "manual window placement."
            ),
            "Open local files: "
            + ("system handler detected." if opener else "use the displayed path."),
            "Local documents: TXT, Markdown, CSV and text PDF. Scans require OCR.",
        ]
    )
