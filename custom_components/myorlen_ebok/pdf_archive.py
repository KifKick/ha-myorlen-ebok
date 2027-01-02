"""Save invoice PDFs to a folder chosen in the options.

A failure here only logs a warning: sensors must not depend on the folder.
"""

from contextlib import suppress
from datetime import date, timedelta
import logging
import os
from pathlib import Path
import re
from tempfile import TemporaryFile

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
LISTED_DEPTH = 3
LISTED_FOLDERS = 200


def list_folders(roots: list[str]) -> list[str]:
    """Return existing folders to choose from; network storage of Home Assistant is below /media."""
    found = []
    for root in sorted(roots):
        for path, names, _files in os.walk(root):
            names[:] = sorted(name for name in names if not name.startswith((".", "@", "#")))
            depth = len(Path(path).relative_to(root).parts)
            if depth:
                found.append(path)
            if depth >= LISTED_DEPTH:
                names.clear()
            if len(found) >= LISTED_FOLDERS:
                return found
    return found


def is_allowed(hass: HomeAssistant, folder: str) -> bool:
    """Allow what Home Assistant allows, except /config/www: its files are served without a login."""
    path = Path(folder)
    return (
        path.is_absolute()
        and hass.config.is_allowed_path(folder)
        and not path.resolve().is_relative_to(Path(hass.config.path("www")).resolve())
    )


def folder_roots(hass: HomeAssistant) -> list[str]:
    """Return the allowed folders worth listing."""
    return [
        str(root) for root in hass.config.allowlist_external_dirs if is_allowed(hass, str(root))
    ]


def prepare_folder(folder: str) -> str | None:
    """Create the last folder of the path when missing; return an error key unless it is writable."""
    path = Path(folder)
    try:
        if not path.is_dir():
            if not path.parent.is_dir():
                return "folder_not_found"
            path.mkdir()
        with TemporaryFile(dir=path, prefix="."):
            pass
    except OSError:
        return "folder_not_writable"
    return None


def available_folder(folder: str) -> Path | None:
    """Return the folder if it is writable. Never create it: a missing one means no share is mounted."""
    path = Path(folder)
    try:
        # The mount point of a lost share may stay behind as a read-only folder.
        with TemporaryFile(dir=path, prefix="."):
            return path
    except OSError:
        pass
    _LOGGER.warning("Folder %s is unavailable; invoices will be saved on a later update", folder)
    return None


def file_token(number: str) -> str:
    """Return the invoice number in a form allowed in file names."""
    return re.sub(r"[^\w.-]+", "_", number.strip())


def is_saved(folder: Path, number: str) -> bool:
    """Whether any file name already contains the number, whatever the user named it."""
    pattern = re.compile(rf"(?<![0-9A-Za-z]){re.escape(file_token(number))}(?!_?\d)", re.IGNORECASE)
    return any(
        pattern.search(path.name)
        for path in folder.iterdir()
        if path.suffix.lower() == ".pdf" and not path.name.startswith(".")
    )


def file_name(
    label: str, number: str, start: date | None, end: date | None, issued: date | None
) -> str:
    """Return "2026-10 Gaz P_12345678_0010_26.pdf", with the days when the period is not a full month."""
    # The middle of the period: a gas invoice for 2.12-1.01 belongs to December.
    month = start + (end - start) / 2 if start and end else issued
    prefix = f"{month:%Y-%m} " if month else ""
    if (
        start
        and end
        and (start.day != 1 or (end + timedelta(days=1)).day != 1 or start.month != end.month)
    ):
        first = (
            f"{start.day}"
            if (start.year, start.month) == (end.year, end.month)
            else f"{start:%d.%m}"
        )
        prefix += f"({first}-{end:%d.%m}) "
    return f"{prefix}{label} {file_token(number)}.pdf"


def save(folder: Path, name: str, content: bytes) -> bool:
    """Write the PDF under a hidden name first, so other programs never read a partial file."""
    if not content.startswith(b"%PDF"):
        _LOGGER.warning("eBOK did not return a PDF of an invoice")
        return False
    target = folder / name
    temporary = folder / f".{name}.part"
    try:
        if target.exists():
            return False
        temporary.write_bytes(content)
        os.replace(temporary, target)
    except OSError as error:
        # The error text would contain the file name, and so the invoice number.
        _LOGGER.warning("Unable to save an invoice PDF (%s)", type(error).__name__)
        # Fails too when the share is gone or read-only.
        with suppress(OSError):
            temporary.unlink(missing_ok=True)
        return False
    return True
