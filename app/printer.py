"""Brother QL-800 printing, or PNG files for dev. Badges are laid out for DK-1234 (60x86 mm die-cut); each USB job
first asks the printer what roll is loaded and fits the image to it, or refuses without sending anything."""
import logging
import threading
import time
from pathlib import Path
from time import sleep  # module attribute so tests can skip the waits
from typing import Callable

from brother_ql.backends.helpers import send
from brother_ql.backends.pyusb import BrotherQLBackendPyUSB
from brother_ql.conversion import convert
from brother_ql.labels import ALL_LABELS, FormFactor, Label
from brother_ql.raster import BrotherQLRaster
from brother_ql.reader import interpret_response
from PIL import Image, ImageOps

log = logging.getLogger(__name__)
_lock = threading.Lock()  # one print job at a time
RETRY_WAITS_S = (2, 4)  # USB only: seconds before each retry after a failed attempt (3 attempts in all)
BADGE_LABEL = "60x86"  # DK-1234: the badge canvas (954x672) is its printable area; offsets are calibrated for it
STATUS_REQUEST = b"\x00" * 200 + b"\x1b\x40" + b"\x1b\x69\x53"  # clear buffer, init, status request
QUERY_TIMEOUT_S = 3  # the printer can take a few seconds to answer; an errored one never does
MEDIA_TTL_S = 5  # the dashboard re-asks the printer at most this often
_media_cache: dict[str, tuple[float, str]] = {}  # target -> (monotonic time, dashboard text)


def shift(img: Image.Image, dx: int, dy: int) -> Image.Image:
    """Move content by (dx, dy) on a white canvas of the same size; anything pushed off an edge is clipped."""
    if not (dx or dy):
        return img
    out = Image.new(img.mode, img.size, 1 if img.mode == "1" else "white")
    out.paste(img, (dx, dy))
    return out


class PrintError(Exception):
    def __init__(self, msg: str, retry: bool = False):
        super().__init__(msg)
        self.retry = retry  # True only when the job never reached the printer, so a retry can't make a duplicate


def _file_printer(out_dir: Path) -> Callable[[Image.Image], None]:
    def print_(img: Image.Image) -> None:
        with _lock:
            out_dir.mkdir(parents=True, exist_ok=True)
            # time_ns keeps names unique when two badges print in the same second
            img.save(out_dir / f"badge-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}.png")

    return print_


def query_media(target: str) -> dict:
    """The printer's status reply (brother_ql.reader.interpret_response). Raises PrintError, retryable only for
    "Device not found"; a printer stuck in an error state sends nothing back."""
    try:
        be = BrotherQLBackendPyUSB(target)
    except Exception as e:
        raise PrintError(f"printer error: {e}", retry=str(e) == "Device not found") from e
    try:
        be.write_timeout = QUERY_TIMEOUT_S * 1000  # ms; brother_ql's default 15 s would hang on a wedged printer
        be.write(STATUS_REQUEST)
        data, deadline = b"", time.monotonic() + QUERY_TIMEOUT_S
        while not data and time.monotonic() < deadline:
            data = be.read()
            if not data:
                time.sleep(0.05)
    except Exception as e:  # a USB error or timeout while asking
        raise PrintError(f"printer not answering: {e}") from e
    else:
        if not data:  # silence: a printer stuck in an error state sends nothing back
            raise PrintError("printer not answering")
        try:
            return interpret_response(data)
        except Exception as e:  # a short or garbled reply
            raise PrintError(f"printer not answering: {e}") from e
    finally:
        be.dispose()


def _plain(error: str) -> str:
    """brother_ql's error text for people: "Cover opened while printing (Except QL-500)" -> "cover open"."""
    return {"Cover opened while printing (Except QL-500)": "cover open"}.get(error, error.split(" (")[0]).lower()


def media_label(m: dict) -> Label:
    """The brother_ql label matching a status reply; PrintError (not retried) when nothing should be sent."""
    if m["errors"]:
        raise PrintError("printer reports: " + "; ".join(_plain(e) for e in m["errors"]))
    if m["media_type"] == "No media":
        raise PrintError("printer reports: no media")
    endless = {"Continuous length tape": True, "Die-cut labels": False}.get(m["media_type"])
    if endless is None:
        raise PrintError(f"unsupported roll: media type {m['media_type']}")
    w, l = m["media_width"], m["media_length"]
    for lab in ALL_LABELS:  # first match: plain "62" before "62red"
        tw, tl = lab.tape_size
        # die-cut length within 1 mm: the table lists DK-1234 as 60x87
        if tw == w and (lab.form_factor == FormFactor.ENDLESS) == endless and (endless or abs(tl - l) <= 1):
            return lab
    raise PrintError(f"unsupported roll: {w} mm continuous" if endless else f"unsupported roll: {w} × {l} mm die-cut")


def fit(img: Image.Image, label: Label, offset: tuple[int, int]) -> tuple[Image.Image, str]:
    """The image laid out for label, and convert()'s rotate. DK-1234: the badge canvas as is, shifted by offset.
    Otherwise scaled (aspect kept, white margins, offset ignored) into the printable area, long side along the
    label's long side; continuous tape is as long as the image needs at full width."""
    if label.identifier == BADGE_LABEL:
        return shift(img, *offset), "90"
    across, along = label.dots_printable
    along = along or round(img.width * across / img.height)
    size, rotate = ((along, across), "90") if along >= across else ((across, along), "0")
    page = ImageOps.contain(img.convert("L"), size)
    out = Image.new("L", size, "white")
    out.paste(page, ((size[0] - page.width) // 2, (size[1] - page.height) // 2))
    return out.convert("1", dither=Image.Dither.NONE), rotate


def _usb_once(target: str, img: Image.Image, offset: tuple[int, int]) -> None:
    label = media_label(query_media(target))  # refuses before anything is sent
    img, rotate = fit(img, label, offset)
    try:
        instructions = convert(
            BrotherQLRaster("QL-800"), [img],
            label=label.identifier, rotate=rotate, threshold=70, dither=False, cut=True,
        )
        result = send(instructions, printer_identifier=target, backend_identifier="pyusb")
    except Exception as e:
        # brother_ql's pyusb backend raises ValueError("Device not found") before writing anything. Any other
        # error (a USB error or timeout) can come from the status read after the job was written, so it may
        # have printed: not retried, an admin can reprint it.
        raise PrintError(f"printer error: {e}", retry=str(e) == "Device not found") from e
    if not result.get("did_print"):
        # "error": the printer reported a fault. Anything else ("sent", "unknown") may have printed without
        # the status arriving in time, so it is not retried.
        outcome = result.get("outcome", "unknown")
        raise PrintError(f"printer did not confirm print: {outcome}", retry=outcome == "error")


def _usb_printer(target: str, offset: tuple[int, int]) -> Callable[[Image.Image], None]:
    def print_(img: Image.Image) -> None:
        with _lock:  # held across retries, so another job can't land between a failed attempt and its retry
            for attempt, wait in enumerate((*RETRY_WAITS_S, None), 1):
                try:
                    return _usb_once(target, img, offset)
                except PrintError as e:
                    log.warning("print attempt %d failed: %s", attempt, e)
                    if not e.retry:
                        raise
                    if wait is None:
                        raise PrintError(f"{e} (after {attempt} attempts)") from e
                    sleep(wait)

    return print_


def make_printer(target: str, out_dir: Path, offset: tuple[int, int] = (0, 0)) -> Callable[[Image.Image], None]:
    """A print function for target. offset=(dx, dy) printer dots shifts DK-1234 badges (the file printer
    always lays out for DK-1234)."""
    if target == "file":
        inner = _file_printer(Path(out_dir))
        return lambda img: inner(shift(img, *offset))
    if target.startswith("usb://"):
        return _usb_printer(target, offset)
    raise ValueError(f"unknown printer target: {target!r}")


def loaded_media(target: str) -> str:
    """The dashboard's line about the loaded roll, re-asked at most every MEDIA_TTL_S; never raises."""
    if not target.startswith("usb://"):
        return "Printing to files (DK-1234 layout)"
    at, text = _media_cache.get(target, (None, ""))
    if at is not None and time.monotonic() - at < MEDIA_TTL_S:
        return text
    if not _lock.acquire(timeout=1):  # a job is printing: don't hold the page for it
        return text or "printer busy"
    try:
        lab = media_label(query_media(target))
        text = "Loaded: " + ("DK-1234 die-cut 60 × 86 mm" if lab.identifier == BADGE_LABEL else
                             f"{lab.tape_size[0]} mm continuous tape" if not lab.tape_size[1] else
                             f"die-cut {lab.tape_size[0]} × {lab.tape_size[1]} mm")
    except Exception as e:
        text = str(e) or type(e).__name__
    finally:
        _lock.release()
    _media_cache[target] = (time.monotonic(), text)
    return text
