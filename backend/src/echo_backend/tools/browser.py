"""Launch Google Chrome with a validated web URL using the platform installation."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit

from echo_backend.foreground import check_effect

TravelMode = Literal["driving", "walking", "bicycling", "transit"]


def blank_chrome_request(prompt: str) -> bool | None:
    """Return the window preference only for an explicit, destination-free launch."""
    match = re.fullmatch(
        r"(?:(?:please|can you|could you) )?(?:open|launch|start) "
        r"(?:(?:a|an|the) )?(?:(?:new|blank) )?(?:google )?chrome"
        r"(?: (?:web (?:navigation )?)?(tab|page|window|browser))?|"
        r"(?:please )?open (?:a |the )?(?:new |blank )?(tab|page|window) in (?:google )?chrome",
        prompt.strip().rstrip(".!?").casefold(),
    )
    return "window" in match.groups() if match else None

def maps_url(place: str, directions: bool, origin: str, mode: TravelMode | None) -> str:
    place, origin = place.strip(), origin.strip()
    if not place:
        raise ValueError("Which place or street address should I open in Google Maps?")
    if origin.casefold() in {"here", "my location", "current location", "my current location"}:
        origin = ""
    params = {"api": "1"}
    if directions or origin or mode:
        action = "dir"
        params["destination"] = place
        if origin:
            params["origin"] = origin
        if mode:
            params["travelmode"] = mode
    else:
        action = "search"
        params["query"] = place
    url = f"https://www.google.com/maps/{action}/?" + urlencode(params)
    if len(url) > 2048:
        raise ValueError("Shorten the starting point or destination for Google Maps.")
    return url


def chrome_executable() -> str:
    if sys.platform == "win32":
        import winreg

        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(
                    hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
                ) as key:
                    value, _ = winreg.QueryValueEx(key, "")
                if Path(value).is_file():
                    return str(value)
            except OSError:
                continue
        for name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            if root := os.getenv(name):
                path = Path(root, "Google/Chrome/Application/chrome.exe")
                if path.is_file():
                    return str(path)
    if sys.platform == "darwin":
        return "/usr/bin/open"
    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chrome.exe" if sys.platform == "win32" else "google-chrome-beta",
    ):
        if executable := shutil.which(name):
            return executable
    raise ValueError("Google Chrome could not be found on this computer.")


def open_chrome(url: str = "", new_window: bool = False) -> str:
    """Open a blank Chrome tab, or an HTTP(S) site. Set new_window for a separate window."""
    target = url.strip() or "chrome://newtab/"
    if url.strip():
        if "://" not in target:
            target = "https://" + target
        parsed = urlsplit(target)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or any(c.isspace() or ord(c) < 32 or c == chr(92) for c in target)
            or parsed.hostname.startswith("-")
        ):
            raise ValueError("Provide an HTTP or HTTPS website address.")
        # Validate the port before handing the URL to Chrome.
        _ = parsed.port
    exe = chrome_executable()
    check_effect()
    if sys.platform == "darwin":
        # LaunchServices resolves Chrome even when installed outside /Applications.
        command = [exe, "-a", "Google Chrome", target]
        if new_window:
            command = [exe, "-na", "Google Chrome", "--args", "--new-window", target]
        subprocess.run(command, check=True, timeout=10, capture_output=True)
    else:
        subprocess.Popen([exe, *(["--new-window"] if new_window else []), target])
    return "Opened " + (target if url.strip() else "a blank page") + " in Google Chrome."
