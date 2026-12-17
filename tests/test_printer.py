import pytest
from brother_ql.conversion import convert
from brother_ql.raster import BrotherQLRaster
from brother_ql.reader import interpret_response
from PIL import Image

from app import printer
from app.printer import PrintError, make_printer


def status(width=60, length=86, media=0x0B, err1=0, err2=0) -> bytes:
    """A QL-800 status reply (32 bytes) as brother_ql.reader parses it: DK-1234 die-cut 60x86 by default."""
    b = bytearray(32)
    b[0:3], b[4], b[8], b[9], b[10], b[11], b[17] = b"\x80\x20\x42", 0x38, err1, err2, width, media, length
    return bytes(b)


DK1234 = status()
DK2205 = status(62, 0, 0x0A)  # 62 mm continuous


@pytest.fixture(autouse=True)
def loaded(monkeypatch):
    """No hardware: every USB print sees a DK-1234 roll unless a test loads another (loaded[0] = bytes)."""
    reply = [DK1234]
    monkeypatch.setattr(printer, "query_media", lambda target: interpret_response(reply[0]))
    return reply


@pytest.fixture
def img():
    return Image.new("1", (954, 672), 1)


def test_file_printer_writes_png(tmp_path, img):
    out = tmp_path / "out"
    make_printer("file", out)(img)
    files = list(out.glob("badge-*.png"))
    assert len(files) == 1
    assert Image.open(files[0]).size == (954, 672)


def test_unknown_target_rejected(tmp_path):
    with pytest.raises(ValueError):
        make_printer("bogus", tmp_path)


@pytest.mark.parametrize("result", [RuntimeError("usb gone"), {"did_print": False, "outcome": "error"}])
def test_usb_failure_raises_printerror(monkeypatch, tmp_path, img, result):
    monkeypatch.setattr(printer, "convert", lambda *a, **k: b"data")

    def fake_send(*a, **k):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(printer, "send", fake_send)
    monkeypatch.setattr(printer, "sleep", lambda s: None)
    with pytest.raises(PrintError):
        make_printer("usb://0x04f9:0x209b", tmp_path)(img)


def test_convert_called_with_60x86_and_rotate(monkeypatch, tmp_path, img):
    calls = {}

    def fake_convert(qlr, images, **kw):
        calls["convert"] = (images, kw)
        return b"data"

    def fake_send(instructions, **kw):
        calls["send"] = (instructions, kw)
        return {"did_print": True}

    monkeypatch.setattr(printer, "convert", fake_convert)
    monkeypatch.setattr(printer, "send", fake_send)
    make_printer("usb://0x04f9:0x209b", tmp_path)(img)
    images, kw = calls["convert"]
    assert images == [img]
    assert kw == dict(label="60x86", rotate="90", threshold=70, dither=False, cut=True)
    assert calls["send"][0] == b"data"
    assert calls["send"][1] == dict(printer_identifier="usb://0x04f9:0x209b", backend_identifier="pyusb")


def test_shift_moves_pixel_and_zero_is_identity():
    im = Image.new("1", (954, 672), 1)
    im.putpixel((100, 50), 0)
    assert printer.shift(im, 0, 0).tobytes() == im.tobytes()
    out = printer.shift(im, -13, -6)
    assert out.size == im.size and out.getpixel((87, 44)) == 0 and out.getpixel((100, 50)) == 1


def test_shift_clips_off_edge():
    im = Image.new("1", (954, 672), 1)
    im.putpixel((2, 2), 0)
    assert printer.shift(im, -5, 0).getextrema()[0] == 1


def test_make_printer_applies_offset(tmp_path):
    im = Image.new("1", (954, 672), 1)
    im.putpixel((100, 50), 0)
    make_printer("file", tmp_path, offset=(-13, -6))(im)
    out = Image.open(next(tmp_path.glob("badge-*.png"))).convert("1")
    assert out.getpixel((87, 44)) == 0


@pytest.mark.parametrize("flag", ["--offset-x", "--offset-y"])
@pytest.mark.parametrize("val", ["61", "-61"])
def test_test_print_rejects_out_of_range_offset(flag, val, capsys):
    from tools import test_print
    with pytest.raises(SystemExit):
        test_print.main(["x", "file", flag, val])
    assert "between -60 and 60" in capsys.readouterr().err


def test_test_print_defaults_from_env(monkeypatch, capsys):
    from tools import test_print
    monkeypatch.setenv("BADGE_OFFSET_X", "-6")
    monkeypatch.setenv("BADGE_OFFSET_Y", "-13")
    monkeypatch.setattr(test_print, "make_printer", lambda t, d, off: lambda img: None)
    test_print.main(["x", "file"])
    assert "offset x=-6 y=-13" in capsys.readouterr().out
    test_print.main(["x", "file", "--offset-x", "3"])
    assert "offset x=3 y=-13" in capsys.readouterr().out


def test_test_print_rejects_unknown_border(capsys):
    from tools import test_print
    with pytest.raises(SystemExit):
        test_print.main(["x", "file", "--border", "bogus"])


def test_test_print_passes_chosen_border(monkeypatch, capsys):
    from tools import test_print
    seen = {}
    monkeypatch.setattr(test_print, "render_badge", lambda *a, **k: seen.update(k) or Image.new("1", (954, 672), 1))
    monkeypatch.setattr(test_print, "make_printer", lambda t, d, off: lambda img: None)
    test_print.main(["x", "file", "--border", "ticket_notches"])
    assert seen["border"] == "ticket_notches"
    assert "border=ticket_notches" in capsys.readouterr().out


def test_test_print_coloring_page_with_offsets(monkeypatch, capsys, tmp_path):
    from tools import test_print
    monkeypatch.setenv("COLORING_DIR", str(tmp_path))
    Image.new("L", (40, 20), 0).save(tmp_path / "page.png")
    printed = []
    monkeypatch.setattr(test_print, "render_badge", lambda *a, **k: pytest.fail("badge rendered"))
    monkeypatch.setattr(test_print, "make_printer", lambda t, d, off: lambda img: printed.append((off, img)))
    test_print.main(["x", "file", "--coloring", "--offset-x", "4"])
    ((off, img),) = printed
    assert off[0] == 4 and img.size == (954, 672) and img.mode == "1"
    assert "coloring page" in capsys.readouterr().out


def test_test_print_coloring_empty_pool_errors(monkeypatch, tmp_path):
    from tools import test_print
    monkeypatch.setenv("COLORING_DIR", str(tmp_path))
    monkeypatch.setattr(test_print, "make_printer", lambda t, d, off: lambda img: pytest.fail("printed"))
    with pytest.raises(SystemExit, match="no readable coloring page"):
        test_print.main(["x", "file", "--coloring"])


@pytest.fixture
def usb(monkeypatch, tmp_path):
    """A USB printer whose send() plays back `outcomes` (an exception or a result dict); waits are recorded."""
    waits, calls, outcomes = [], [], []
    monkeypatch.setattr(printer, "convert", lambda *a, **k: b"data")
    monkeypatch.setattr(printer, "sleep", lambda s: waits.append((s, printer._lock.locked())))

    def fake_send(*a, **k):
        calls.append(printer._lock.locked())
        r = outcomes.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(printer, "send", fake_send)
    return make_printer("usb://0x04f9:0x209b", tmp_path), outcomes, calls, waits


def test_usb_retry_succeeds_on_second_attempt(usb, img):
    p, outcomes, calls, waits = usb
    outcomes += [ValueError("Device not found"), {"did_print": True}]
    p(img)
    assert len(calls) == 2 and waits == [(2, True)]


def test_usb_gives_up_after_three_attempts_waiting_2_then_4_under_the_lock(usb, img):
    p, outcomes, calls, waits = usb
    outcomes += [ValueError("Device not found"), {"did_print": False, "outcome": "error"}, ValueError("Device not found")]
    with pytest.raises(PrintError, match="after 3 attempts"):
        p(img)
    assert calls == [True, True, True] and waits == [(2, True), (4, True)]
    assert not printer._lock.locked()


@pytest.mark.parametrize("outcome", ["sent", "unknown", None])
def test_usb_unconfirmed_print_is_not_retried(usb, img, outcome):
    """Sent but not confirmed may already be on the label: a retry would hand the guest a duplicate."""
    p, outcomes, calls, waits = usb
    outcomes += [{"did_print": False, **({"outcome": outcome} if outcome else {})}]
    with pytest.raises(PrintError, match="did not confirm"):
        p(img)
    assert len(calls) == 1 and waits == []


def test_usb_error_after_the_write_is_not_retried(usb, img):
    """A USB error or timeout can come from the status read after the job was written: no retry, no duplicate."""
    p, outcomes, calls, waits = usb
    outcomes += [OSError("[Errno 110] Operation timed out")]
    with pytest.raises(PrintError, match="timed out"):
        p(img)
    assert len(calls) == 1 and waits == []


REAL_QUERY = printer.query_media  # the autouse fixture replaces it; these tests drive it with a fake backend


def _sent(monkeypatch):
    """Spy on the real convert and capture what reaches send()."""
    seen = {}

    def spy_convert(qlr, images, **kw):
        seen["image"], seen["kw"] = images[0], kw
        return convert(qlr, images, **kw)

    monkeypatch.setattr(printer, "convert", spy_convert)
    monkeypatch.setattr(printer, "send", lambda instructions, **kw: seen.update(sent=instructions) or {"did_print": True})
    return seen


def _badge_like():
    im = Image.new("1", (954, 672), 1)
    im.paste(0, (467, 326, 487, 346))  # a 20-dot block at the centre
    im.paste(0, (30, 30, 924, 40))  # a border-ish line
    return im


def test_60x86_sends_the_same_bytes_as_before(monkeypatch, tmp_path):
    """DK-1234: offsets, label, rotation and raster exactly as before media detection existed."""
    seen, im = _sent(monkeypatch), _badge_like()
    make_printer("usb://0x04f9:0x209b", tmp_path, offset=(-6, -13))(im)
    before = convert(BrotherQLRaster("QL-800"), [printer.shift(im, -6, -13)],
                     label="60x86", rotate="90", threshold=70, dither=False, cut=True)
    assert seen["sent"] == before


@pytest.mark.parametrize("length", [86, 87])  # brother_ql's table says 87; the printer may report either
def test_dk1234_length_maps_to_60x86(length):
    assert printer.media_label(interpret_response(status(60, length))).identifier == "60x86"


def test_continuous_62_fills_the_tape_width_and_ignores_offsets(monkeypatch, tmp_path, loaded):
    loaded[0] = DK2205
    seen = _sent(monkeypatch)
    make_printer("usb://0x04f9:0x209b", tmp_path, offset=(20, 20))(_badge_like())
    assert seen["kw"] == dict(label="62", rotate="90", threshold=70, dither=False, cut=True)
    out = seen["image"]
    assert out.mode == "1" and out.size == (988, 696)  # 954x672 scaled to the 696 printable dots across 62 mm
    assert out.getpixel((494, 348)) == 0 and out.getpixel((494 + 21, 348 + 21)) == 255  # centred, not shifted


@pytest.mark.parametrize("label", ["62x29", "29x90", "62x100", "17x54", "52x29"])
def test_other_die_cut_scales_into_the_printable_area(monkeypatch, tmp_path, loaded, label):
    w, l = (int(x) for x in label.split("x"))
    loaded[0] = status(w, l)
    seen = _sent(monkeypatch)  # the real convert rejects an image of the wrong size for the label
    make_printer("usb://0x04f9:0x209b", tmp_path, offset=(20, 20))(_badge_like())
    assert seen["kw"]["label"] == label and seen["sent"]
    assert seen["image"].getextrema() == (0, 255)  # content survived the scaling


@pytest.mark.parametrize("reply, msg", [
    (status(media=0x00), "printer reports: no media"),
    (status(err2=0x10), "printer reports: cover open"),
    (status(70, 0, 0x0A), "unsupported roll: 70 mm continuous"),
    (status(60, 50), "unsupported roll: 60 × 50 mm die-cut"),
    (status(62, 0, 0x7F), "unsupported roll: media type 127"),
])
def test_refused_media_never_sends(monkeypatch, tmp_path, loaded, img, reply, msg):
    loaded[0] = reply
    monkeypatch.setattr(printer, "convert", lambda *a, **k: pytest.fail("converted"))
    monkeypatch.setattr(printer, "send", lambda *a, **k: pytest.fail("sent"))
    with pytest.raises(PrintError, match=msg) as e:
        make_printer("usb://0x04f9:0x209b", tmp_path)(img)
    assert not e.value.retry


class FakeBackend:
    replies: list = []

    def __init__(self, target):
        self.written, self.disposed = [], False
        FakeBackend.last = self

    def write(self, data):
        self.written.append(data)

    def read(self, length=32):
        return self.replies.pop(0) if self.replies else b""

    def dispose(self):
        self.disposed = True


def test_query_media_polls_until_the_reply(monkeypatch):
    monkeypatch.setattr(printer, "BrotherQLBackendPyUSB", FakeBackend)
    monkeypatch.setattr(FakeBackend, "replies", [b"", b"", DK2205])
    m = REAL_QUERY("usb://0x04f9:0x209b")
    assert (m["media_type"], m["media_width"], m["media_length"]) == ("Continuous length tape", 62, 0)
    assert FakeBackend.last.written == [b"\x00" * 200 + b"\x1b\x40\x1b\x69\x53"] and FakeBackend.last.disposed


def test_query_media_silent_printer_is_a_refusal(monkeypatch, tmp_path, img):
    monkeypatch.setattr(printer, "BrotherQLBackendPyUSB", FakeBackend)
    monkeypatch.setattr(FakeBackend, "replies", [])
    monkeypatch.setattr(printer, "QUERY_TIMEOUT_S", 0.05)
    monkeypatch.setattr(printer, "query_media", REAL_QUERY)
    monkeypatch.setattr(printer, "send", lambda *a, **k: pytest.fail("sent"))
    with pytest.raises(PrintError, match="printer not answering") as e:
        make_printer("usb://0x04f9:0x209b", tmp_path)(img)
    assert not e.value.retry and FakeBackend.last.disposed


def test_query_media_device_not_found_is_retryable(monkeypatch):
    def missing(target):
        raise ValueError("Device not found")

    monkeypatch.setattr(printer, "BrotherQLBackendPyUSB", missing)
    with pytest.raises(PrintError, match="Device not found") as e:
        REAL_QUERY("usb://0x04f9:0x209b")
    assert e.value.retry


def test_loaded_media_text_is_cached_and_never_raises(monkeypatch):
    monkeypatch.setattr(printer, "_media_cache", {})
    calls = []

    def query(target):
        calls.append(target)
        if len(calls) > 1:
            raise RuntimeError("usb gone")
        return interpret_response(DK2205)

    monkeypatch.setattr(printer, "query_media", query)
    t = [100.0]
    monkeypatch.setattr(printer.time, "monotonic", lambda: t[0])
    usb = "usb://0x04f9:0x209b"
    assert printer.loaded_media(usb) == "Loaded: 62 mm continuous tape"
    assert printer.loaded_media(usb) == "Loaded: 62 mm continuous tape" and len(calls) == 1  # cached
    t[0] += printer.MEDIA_TTL_S
    assert printer.loaded_media(usb) == "usb gone"
    assert printer.loaded_media("file") == "Printing to files (DK-1234 layout)"


def test_cover_open_reads_plainly():
    from app.printer import _plain
    assert _plain("Cover opened while printing (Except QL-500)") == "cover open"
    assert _plain("End of media (die-cut size only)") == "end of media"
