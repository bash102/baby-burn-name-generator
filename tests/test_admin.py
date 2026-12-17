import base64
import threading
import time
from dataclasses import replace

import pytest
from brother_ql.reader import interpret_response
from PIL import Image

from app.config import SAMPLE_DIR
from app import admin, printer
from app.admin import preview_key
from app.content import append_entry, load_content
from app.printer import PrintError, make_printer
from test_printer import DK1234, DK2205
from test_web import Kiosk

PIN = "s3cret"
AUTH = {"Authorization": "Basic " + base64.b64encode(f"anyone:{PIN}".encode()).decode()}
POST = {**AUTH, "Origin": "http://localhost"}


def draft(id_, name="Draft <b>Baby</b>", **kw):
    return {"id": id_, "name": name, "tags": ["dust"], "status": "draft", "needs_owner": False, "note": "", **kw}


@pytest.fixture
def k(tmp_path, sample_content_dir):
    append_entry(sample_content_dir, "names", draft("d1"))
    append_entry(sample_content_dir, "names", draft("d2", "Needy Tot", needs_owner=True, note="check <i>this</i>"))
    append_entry(sample_content_dir, "names", draft("d3", "Fave Tot", note="favorite"))
    k = Kiosk(tmp_path, sample_content_dir)
    k.state.cfg = replace(k.state.cfg, admin_pin=PIN)
    return k


def post(k, url, **kw):
    return k.c.post(url, headers=POST, **kw)


def test_requires_pin(k):
    for url in ("/admin", "/admin/review", "/admin/preview/d1.png"):
        assert k.c.get(url).status_code == 401
        assert k.c.get(url, headers={"Authorization": "Basic " + base64.b64encode(b"x:wrong").decode()}).status_code == 401
        assert k.c.get(url, headers=AUTH).status_code == 200


@pytest.mark.parametrize("pin", ["", "change-me"])
def test_unset_pin_disables_admin(k, pin):
    k.state.cfg = replace(k.state.cfg, admin_pin=pin)
    r = k.c.get("/admin", headers={"Authorization": "Basic " + base64.b64encode(f"x:{pin}".encode()).decode()})
    assert r.status_code == 503 and b"ADMIN_PIN" in r.data


def test_csrf_origin_check(k):
    body = {"kind": "names", "id": "d1", "status": "approved"}
    assert k.c.post("/admin/status", headers=AUTH, json=body).status_code == 403
    assert k.c.post("/admin/status", headers={**AUTH, "Origin": "http://evil.example"}, json=body).status_code == 403
    assert k.c.post("/admin/status", headers={**AUTH, "Referer": "http://localhost/admin/review"}, json=body).status_code == 200


def test_approve_makes_name_pickable(k):
    assert "d1" not in {n.id for n in k.state.names._pool}
    assert post(k, "/admin/status", json={"kind": "names", "id": "d1", "status": "approved"}).status_code == 200
    assert "d1" in {n.id for n in k.state.names._pool}
    assert post(k, "/admin/status", json={"kind": "names", "id": "d1", "status": "rejected"}).status_code == 200
    assert "d1" not in {n.id for n in k.state.names._pool}


def test_add_question_appears_in_quiz(k):
    r = post(k, "/admin/add", data={"kind": "questions", "prompt": "Best snack?", "opt_a": "Dust", "correct_a": "on",
                                    "opt_b": "Glitter", "tags_b": "sparkle", "quip": "Crunchy."})
    assert r.status_code == 302 and "Added" in r.headers["Location"]
    k.state.rng.sample = lambda pop, n: list(pop)[-n:]  # newest questions
    qs = k.c.get("/api/quiz").get_json()["questions"]
    q = next(q for q in qs if q["prompt"] == "Best snack?")
    assert [o["correct"] for o in q["options"]] == [True, False]


def test_add_single_question_with_two_correct_options(k):
    r = post(k, "/admin/add", data={"kind": "questions", "type": "single", "prompt": "Best hat?", "opt_a": "Fur",
                                    "correct_a": "on", "opt_b": "Feathers", "correct_b": "on", "opt_c": "None"})
    assert r.status_code == 302 and "Added" in r.headers["Location"]
    k.state.rng.sample = lambda pop, n: list(pop)[-n:]  # newest questions
    q = next(q for q in k.c.get("/api/quiz").get_json()["questions"] if q["prompt"] == "Best hat?")
    assert q["type"] == "single" and [o["correct"] for o in q["options"]] == [True, True, False]


def test_add_name_and_tagline(k):
    post(k, "/admin/add", data={"kind": "names", "name": "New Tot", "tags": "Dust, gnome"})
    post(k, "/admin/add", data={"kind": "taglines", "text": "Fresh dust"})
    n = next(n for n in k.state.content.names if n.name == "New Tot")
    assert n.status == "approved" and n.tags == {"dust", "gnome"} and n in k.state.names._pool
    assert any(t.text == "Fresh dust" for t in k.state.content.approved_taglines)


def test_reload_failure_keeps_old_content(k, monkeypatch):
    reloads = []
    real = k.state.reload_content
    monkeypatch.setattr(k.state, "reload_content", lambda: reloads.append(1) or real())
    (k.cfg.content_dir / "names.yaml").write_text("- {id: broken")
    r = post(k, "/admin/status", json={"kind": "names", "id": "d1", "status": "approved"})
    assert r.status_code == 400 and r.get_json()["error"] and reloads  # the error path still reloads
    assert k.c.get("/api/quiz").status_code == 200
    assert b"Content error" in k.c.get("/admin", headers=AUTH).data


def test_sample_content_is_read_only(k):
    k.state.cfg = replace(k.state.cfg, content_dir=SAMPLE_DIR)
    before = (SAMPLE_DIR / "names.yaml").read_bytes()
    r = post(k, "/admin/status", json={"kind": "names", "id": "lil-gnomesayer", "status": "rejected"})
    assert r.status_code == 400 and "public sample content" in r.get_json()["error"]
    post(k, "/admin/add", data={"kind": "taglines", "text": "Nope"})
    assert (SAMPLE_DIR / "names.yaml").read_bytes() == before
    assert b"Using public sample content" in k.c.get("/admin", headers=AUTH).data


def test_review_page(k):
    html = k.c.get("/admin/review?kind=names&status=draft", headers=AUTH).data.decode()
    assert "Draft &lt;b&gt;Baby&lt;/b&gt;" in html and "<b>Baby</b>" not in html  # escaped
    assert f'loading="lazy" alt="badge preview" src="/admin/preview/d1.png?v={preview_key("Draft <b>Baby</b>")}"' in html
    assert "check &lt;i&gt;this&lt;/i&gt;" in html and "row needs" in html
    assert html.index("Fave Tot") < html.index("Needy Tot") < html.index("Draft &lt;b&gt;")  # favorite, then needs_owner
    only = k.c.get("/admin/review?kind=names&status=draft&needs_owner=1", headers=AUTH).data.decode()
    assert "Needy Tot" in only and "Fave Tot" not in only
    qs = k.c.get("/admin/review?kind=questions&status=approved", headers=AUTH).data.decode()
    assert "(correct)" in qs and "Quip:" in qs
    assert 'data-s="approved" aria-pressed="true"' in qs and 'data-s="rejected" aria-pressed="false"' in qs
    empty = k.c.get("/admin/review?kind=taglines&status=rejected", headers=AUTH).data.decode()
    assert 'No rejected taglines. <a href="/admin/review?kind=taglines&amp;status=">Show all statuses</a>' in empty
    tagged = k.c.get("/admin/review?kind=names&status=rejected&tag=nope", headers=AUTH).data.decode()
    assert "Nothing matches these filters." in tagged


def test_preview_png(k):
    r = k.c.get("/admin/preview/d1.png", headers=AUTH)
    assert r.mimetype == "image/png" and r.data.startswith(b"\x89PNG")
    assert k.c.get("/admin/preview/nope.png", headers=AUTH).status_code == 404


def _spy_render(monkeypatch):
    calls = []
    real = admin.render_badge
    monkeypatch.setattr(admin, "render_badge", lambda *a, **kw: calls.append(a) or real(*a, **kw))
    return calls

def test_preview_cache_hit_skips_render(k, monkeypatch):
    calls = _spy_render(monkeypatch)
    v = preview_key("Draft <b>Baby</b>")
    first = k.c.get(f"/admin/preview/d1.png?v={v}", headers=AUTH)
    second = k.c.get(f"/admin/preview/d1.png?v={v}", headers=AUTH)
    assert len(calls) == 1 and first.data == second.data and first.data.startswith(b"\x89PNG")
    assert second.headers["Cache-Control"] == "private, max-age=2592000, immutable"
    assert (k.cfg.data_dir / "previews" / admin.LAYOUT / f"{v}.png").read_bytes() == first.data
    stale = k.c.get("/admin/preview/d1.png?v=old", headers=AUTH)
    assert stale.data == first.data and "immutable" not in stale.headers["Cache-Control"]
    assert len(calls) == 1

def test_preview_served_when_cache_dir_unwritable(k, monkeypatch):
    def boom(*a, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(admin.Path, "write_bytes", boom)
    r = k.c.get("/admin/preview/d1.png", headers=AUTH)
    assert r.status_code == 200 and r.data.startswith(b"\x89PNG")
    assert not list((k.cfg.data_dir / "previews").rglob("*.tmp"))


def test_preview_render_is_deterministic(k, monkeypatch):
    a = k.c.get("/admin/preview/d1.png", headers=AUTH).data
    for f in (k.cfg.data_dir / "previews").rglob("*.png"):
        f.unlink()
    assert k.c.get("/admin/preview/d1.png", headers=AUTH).data == a

def test_preview_key_tracks_name_text():
    assert preview_key("Dusty Tot") == preview_key("Dusty Tot") != preview_key("Dusty Tots")

def test_preview_old_layouts_removed(k):
    old = k.cfg.data_dir / "previews" / "oldlayout"
    old.mkdir(parents=True)
    (old / "x.png").write_bytes(b"stale")
    assert k.c.get("/admin/preview/d1.png", headers=AUTH).status_code == 200
    assert not old.exists() and [p.name for p in (k.cfg.data_dir / "previews").iterdir()] == [admin.LAYOUT]

def test_status_click_installs_content_without_reload(k, monkeypatch):
    monkeypatch.setattr(k.state, "reload_content", lambda: pytest.fail("reload_content called"))
    assert post(k, "/admin/status", json={"kind": "names", "id": "d1", "status": "approved"}).status_code == 200
    assert k.state.content == load_content(k.cfg.content_dir) and k.state.content_error is None
    assert "d1" in {n.id for n in k.state.names._pool}
    assert "Draft &lt;b&gt;Baby&lt;/b&gt;" in k.c.get("/admin/review?kind=names&status=approved", headers=AUTH).data.decode()
    k.state.names.set_pool([n for n in k.state.names._pool if n.id == "d1"])  # only d1 left to draw
    assert k.state.names.pick(set(), k.state.rng) == ("d1", "Draft <b>Baby</b>")
    r = post(k, "/admin/add", data={"kind": "names", "name": "Fresh Tot", "tags": "dust"})
    assert r.status_code == 302 and any(n.name == "Fresh Tot" for n in k.state.content.approved_names)

def test_concurrent_writes_install_in_write_order(k, monkeypatch):
    first_wrote, real = threading.Event(), admin.set_status

    def slow_first(*a):  # the first click writes, then stalls before it can install
        c = real(*a)
        if not first_wrote.is_set():
            first_wrote.set()
            time.sleep(0.3)  # without the lock, the second click writes and installs in here
        return c

    monkeypatch.setattr(admin, "set_status", slow_first)
    click = lambda s: k.app.test_client().post(
        "/admin/status", headers=POST, json={"kind": "names", "id": "d1", "status": s})
    a = threading.Thread(target=click, args=("approved",))
    a.start()
    assert first_wrote.wait(5)
    b = threading.Thread(target=click, args=("rejected",))
    b.start()
    a.join(), b.join()
    on_disk = next(n for n in load_content(k.cfg.content_dir).names if n.id == "d1")
    served = next(n for n in k.state.content.names if n.id == "d1")
    assert on_disk.status == served.status == "rejected"  # the second write wins in both
    assert "d1" not in {n.id for n in k.state.names._pool}

def test_dashboard(k):
    k.state.content = replace(k.state.content, warnings=["watch <this>"])
    html = k.c.get("/admin", headers=AUTH).data.decode()
    assert "watch &lt;this&gt;" in html and k.state.cloud.album_url() in html
    assert "Names remaining" in html and "Cloud errors" in html


def _raises(e):
    def query(target):
        raise e
    return query


@pytest.mark.parametrize("query, shown", [
    (lambda t: interpret_response(DK2205), "Loaded: 62 mm continuous tape"),
    (lambda t: interpret_response(DK1234), "Loaded: DK-1234 die-cut 60 × 86 mm"),
    (_raises(PrintError("printer not answering: no reply")), "printer not answering: no reply"),
    (_raises(RuntimeError("usb stack fell over")), "usb stack fell over"),
])
def test_dashboard_shows_loaded_roll(k, monkeypatch, query, shown):
    monkeypatch.setattr(printer, "_media_cache", {})
    monkeypatch.setattr(printer, "query_media", query)
    k.state.cfg = replace(k.state.cfg, printer="usb://0x04f9:0x209b")
    r = k.c.get("/admin", headers=AUTH)
    assert r.status_code == 200 and shown in r.data.decode()


def test_dashboard_file_printer_roll(k):
    assert "Printing to files (DK-1234 layout)" in k.c.get("/admin", headers=AUTH).data.decode()


def test_provider_switch(k):
    assert post(k, "/admin/provider", json={"name": "bogus"}).status_code == 400
    assert post(k, "/admin/provider", json={"name": "fake"}).status_code == 200


def test_reprint(k, tmp_path):
    def jammed(img):
        raise PrintError("jammed")

    k.state.printer = jammed
    k.finish(k.session())  # printing fails but the badge is recorded
    k.finish(k.session())
    second, first = (b["id"] for b in k.state.names.badges())  # newest first
    assert first != second
    assert f'{{&#34;id&#34;: &#34;{first}&#34;}}' in k.c.get("/admin/reprints", headers=AUTH).data.decode()
    assert post(k, "/admin/reprint", json={"id": first}).status_code == 502
    assert k.state.names.badge(first)["printed"] == 0
    out = tmp_path / "reprints"
    k.state.printer = make_printer("file", out)
    assert post(k, "/admin/reprint", json={"id": first}).status_code == 200
    (png,) = out.glob("*.png")
    assert Image.open(png).size == (954, 672)
    assert k.state.names.badge(first)["printed"] == 1
    for bad in ({"id": "nope"}, {"index": 0}, {}):
        r = post(k, "/admin/reprint", json=bad)
        assert r.status_code == 404 and r.get_json()["error"]
    assert post(k, "/admin/test-print").status_code == 200 and len(list(out.glob("*.png"))) == 2


def test_reprint_is_pixel_identical(k, tmp_path):
    out = tmp_path / "prints"
    k.state.printer = make_printer("file", out)
    k.finish(k.session())
    (bid,) = (b["id"] for b in k.state.names.badges())
    assert post(k, "/admin/reprint", json={"id": bid}).status_code == 200
    a, b = sorted(out.glob("*.png"))
    assert Image.open(a).tobytes() == Image.open(b).tobytes()


def test_reprints_page_searches_and_flags_failed_first(k):
    names = k.state.names
    names.add_badge("ok1", "n1", "Dusty <b>Bob</b>", "<i>tag</i>", 3, None, True)
    names.add_badge("bad1", "n2", "Sandy Sue", "t", None, None, False)
    names.add_badge("ok2", "n3", "DUSTY Cal", "t", None, None, True)
    page = k.c.get("/admin/reprints", headers=AUTH).data.decode()
    assert page.index("Sandy Sue") < page.index("DUSTY Cal") < page.index("Dusty &lt;b&gt;Bob")
    assert "&lt;i&gt;tag&lt;/i&gt;" in page and "<b>Bob" not in page and "not printed" in page
    page = k.c.get("/admin/reprints?q=dusty", headers=AUTH).data.decode()
    assert "DUSTY Cal" in page and "Bob" in page and "Sandy Sue" not in page
    assert 'href="/admin/reprints"' in k.c.get("/admin", headers=AUTH).data.decode()  # nav link


def test_test_coloring_page(k, tmp_path, sample_content_dir):
    assert k.c.post("/admin/test-coloring", headers=AUTH).status_code == 403  # same CSRF guard
    assert k.c.post("/admin/test-coloring", headers={"Origin": "http://localhost"}).status_code == 401
    out = tmp_path / "coloring-prints"
    k.state.printer = make_printer("file", out)
    r = post(k, "/admin/test-coloring")
    assert r.status_code == 409 and "no readable coloring page" in r.get_json()["error"]
    assert not out.exists()
    (sample_content_dir / "coloring").mkdir()
    Image.new("L", (40, 20), 0).save(sample_content_dir / "coloring" / "page.png")
    assert post(k, "/admin/test-coloring").status_code == 200
    (png,) = out.glob("*.png")
    assert Image.open(png).size == (954, 672)
    def unplugged(img):
        raise OSError("usb gone")

    k.state.printer = unplugged
    r = post(k, "/admin/test-coloring")
    assert r.status_code == 502 and "usb gone" in r.get_json()["error"]


def test_dashboard_shows_coloring_odds_and_pool(k, sample_content_dir):
    def page():
        return k.c.get("/admin", headers=AUTH).data.decode()

    assert 'data-post="/admin/test-coloring"' in page()
    assert "Coloring bonus: off" in page()  # the test kiosk turns it off
    k.state.cfg = replace(k.state.cfg, coloring_odds=8)
    assert "Coloring bonus: 1 in 8 guests, pool empty (inactive)" in page()
    (sample_content_dir / "coloring").mkdir()
    for n in ("a.png", "readme.txt"):
        (sample_content_dir / "coloring" / n).write_bytes(b"x")
    assert "Coloring bonus: 1 in 8 guests, 1 page in pool" in page()
    (sample_content_dir / "coloring" / "b.JPEG").write_bytes(b"x")
    assert "Coloring bonus: 1 in 8 guests, 2 pages in pool" in page()


def test_unlistable_pool_degrades(k, sample_content_dir, monkeypatch):
    (sample_content_dir / "coloring").mkdir()
    Image.new("L", (40, 20), 0).save(sample_content_dir / "coloring" / "page.png")

    def denied(self):
        raise PermissionError("denied")

    monkeypatch.setattr(type(sample_content_dir), "iterdir", denied)
    k.state.cfg = replace(k.state.cfg, coloring_odds=8)
    assert "pool empty (inactive)" in k.c.get("/admin", headers=AUTH).data.decode()
    r = post(k, "/admin/test-coloring")
    assert r.status_code == 409 and r.get_json()["error"]


def test_print_any_exception_is_json(k):
    def unplugged(img):
        raise OSError("usb gone")

    k.state.printer = unplugged
    r = post(k, "/admin/test-print")
    assert r.status_code == 502 and "usb gone" in r.get_json()["error"]


def test_status_bulk(k, monkeypatch):
    reloads = []
    real = k.state.reload_content
    monkeypatch.setattr(k.state, "reload_content", lambda: reloads.append(1) or real())
    r = post(k, "/admin/status-bulk", json={"kind": "names", "ids": ["d1", "d2"], "status": "approved",
                                            "include_needs_owner": True})
    assert r.status_code == 200 and r.get_json() == {"ok": True} and not reloads
    assert {"d1", "d2"} <= {n.id for n in k.state.names._pool}


def test_status_bulk_bad_id_writes_nothing(k):
    path = k.cfg.content_dir / "names.yaml"
    before = path.read_bytes()
    r = post(k, "/admin/status-bulk", json={"kind": "names", "ids": ["d1", "nope"], "status": "approved"})
    assert r.status_code == 400 and "nope" in r.get_json()["error"]
    assert path.read_bytes() == before
    for bad in ({"kind": "names", "ids": "d1", "status": "approved"},
                {"kind": "names", "ids": [["d1"]], "status": "approved"}):
        assert post(k, "/admin/status-bulk", json=bad).status_code == 400
    assert path.read_bytes() == before


def test_non_dict_json_body_is_400(k):
    for url in ("/admin/status", "/admin/status-bulk", "/admin/provider", "/admin/reprint"):
        r = post(k, url, json=[1, 2])
        assert r.status_code == 400 and r.get_json()["error"], url


def test_admin_trailing_slash_redirects(k):
    r = k.c.get("/admin/", headers=AUTH)
    assert r.status_code in (301, 302, 308) and r.headers["Location"].endswith("/admin")


def test_review_copy(k):
    html = k.c.get("/admin/review?kind=names&status=draft", headers=AUTH).data.decode()
    assert "needs your review</label>" in html and "Needs your review: check" in html
    assert "needs owner" not in html.lower()
    assert "(resets to the .env value on restart)" in k.c.get("/admin", headers=AUTH).data.decode()


def test_status_bulk_refuses_flagged_approval_unless_included(k):
    path = k.cfg.content_dir / "names.yaml"
    before = path.read_bytes()
    r = post(k, "/admin/status-bulk", json={"kind": "names", "ids": ["d1", "d2"], "status": "approved"})
    assert r.status_code == 400 and "d2" in r.get_json()["error"] and path.read_bytes() == before
    r = post(k, "/admin/status-bulk", json={"kind": "names", "ids": ["d2"], "status": "rejected"})
    assert r.status_code == 200  # only approving a flagged row needs the opt-in
    r = post(k, "/admin/status-bulk", json={"kind": "names", "ids": ["d1"], "status": "approved"})
    assert r.status_code == 200


def test_review_page_approve_all_skips_flagged(k):
    page = k.c.get("/admin/review?kind=names&status=draft", headers=AUTH).data.decode()
    assert "include_needs_owner" in page and "skipped" in page


def test_reprint_keeps_photo_qr(k, monkeypatch):
    import app.admin as admin

    calls = []
    real = admin.render_badge
    monkeypatch.setattr(admin, "render_badge", lambda *a, **kw: calls.append(kw) or real(*a, **kw))
    r = k.finish(k.session())
    (bid,) = (b["id"] for b in k.state.names.badges())
    assert post(k, "/admin/reprint", json={"id": bid}).status_code == 200
    assert calls[-1]["qr_url"] == r["photo_url"] and r["photo_url"]


def test_edit_installs_without_reload_and_kiosk_serves_it(k, monkeypatch):
    monkeypatch.setattr(k.state, "reload_content", lambda: pytest.fail("reload_content called"))
    old = preview_key("Dusty Bottom")
    r = post(k, "/admin/edit", json={"kind": "names", "id": "dusty-bottom",
                                     "fields": {"name": "Dusty Tush", "tags": ["Dust", "gnome"]}})
    row = r.get_json()["row"]
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert row == {"name": "Dusty Tush", "tags": ["dust", "gnome"], "words": [], "key": preview_key("Dusty Tush")} and row["key"] != old
    assert k.state.content == load_content(k.cfg.content_dir)
    k.state.names.set_pool([n for n in k.state.names._pool if n.id == "dusty-bottom"])
    assert k.state.names.pick(set(), k.state.rng) == ("dusty-bottom", "Dusty Tush")

    r = post(k, "/admin/edit", json={"kind": "questions", "id": "margarita", "fields": {
        "prompt": "Playa margarita?", "quip": "", "options": [{"id": "a", "text": "Gatorade", "correct": True},
                                                              {"id": "b", "text": "Tequila"}]}})
    assert r.status_code == 200 and r.get_json()["row"]["prompt"] == "Playa margarita?"
    r = post(k, "/admin/edit", json={"kind": "questions", "id": "first_burn", "fields": {"prompt": "First one?"}})
    assert r.status_code == 200
    k.state.rng.sample = lambda pop, n: [q for q in pop if q.id == "margarita"]
    qs = k.c.get("/api/quiz").get_json()["questions"]
    assert [q["prompt"] for q in qs] == ["First one?", "Playa margarita?"]
    assert [o["text"] for o in qs[1]["options"]] == ["Gatorade", "Tequila"] and qs[1]["quip"] == ""

    post(k, "/admin/edit", json={"kind": "taglines", "id": "tiny-burner", "fields": {"text": "Tiny, dusty"}})
    assert "Tiny, dusty" in {t.text for t in k.state.content.approved_taglines}


def test_edit_invalid_is_400_and_writes_nothing(k):
    path = k.cfg.content_dir / "names.yaml"
    before = path.read_bytes()
    for body in ({"kind": "names", "id": "dusty-bottom", "fields": {"name": "x" * 41}},
                 {"kind": "names", "id": "dusty-bottom", "fields": {"name": "Captain Cocaine"}},
                 {"kind": "names", "id": "dusty-bottom", "fields": {"status": "rejected"}},
                 {"kind": "names", "id": "dusty-bottom", "fields": {"tags": "dust"}},
                 {"kind": "names", "id": "nope", "fields": {"name": "Nope"}},
                 {"kind": "bogus", "id": "x", "fields": {}},
                 {"kind": "names", "id": "dusty-bottom", "fields": ["name"]},
                 {"kind": "questions", "id": "margarita", "fields": {"options": [
                     {"id": ["a"], "text": "x", "correct": True}, {"text": "y"}]}}):
        r = post(k, "/admin/edit", json=body)
        assert r.status_code == 400 and r.get_json()["error"], body
    r = post(k, "/admin/edit", json={"kind": "questions", "id": "first_burn",
                                     "fields": {"options": [{"id": "bb1", "text": "x"}, {"id": "bb2", "text": "y"}]}})
    assert r.status_code == 400 and "fixed" in r.get_json()["error"]
    assert path.read_bytes() == before


def test_edit_guarded(k):
    body = {"kind": "names", "id": "d1", "fields": {"name": "Hacked"}}
    assert k.c.post("/admin/edit", headers={"Origin": "http://localhost"}, json=body).status_code == 401
    assert k.c.post("/admin/edit", headers={**AUTH, "Origin": "http://evil.example"}, json=body).status_code == 403
    assert not any(n.name == "Hacked" for n in load_content(k.cfg.content_dir).names)


@pytest.mark.parametrize("kind", ["names", "questions", "taglines"])
def test_review_rows_have_edit(k, kind):
    if kind == "names":
        append_entry(k.cfg.content_dir, "names", draft("xss", "<script>alert(1)</script>"))
        k.state.reload_content()
    html = k.c.get(f"/admin/review?kind={kind}&status=", headers=AUTH).data.decode()
    rows = html.count('class="row ')
    assert rows and html.count('class="edit"') == rows and html.count("data-edit=") == rows
    assert "<script>alert" not in html
    if kind == "names":
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "&#34;name&#34;: &#34;\\u003cscript\\u003ealert(1)\\u003c/script\\u003e&#34;" in html
    if kind == "questions":
        assert 'maxlength="200"' in html and '"max_prompt": 200' in html
        for label in ('"Question"', '"Type"', '"Answer "', '" correct"', '"tags"', '"Quip"'):
            assert label in html, label  # visible labels in the edit form
    assert 'className: "save"' in html and '"Escape"' in html


@pytest.mark.parametrize("kind,caps", [("names", ["MAX_NAME"]), ("taglines", ["MAX_TAGLINE"]),
                                       ("questions", ["MAX_OPTION", "MAX_QUIP"])])
def test_add_form_maxlength_matches_content_caps(k, kind, caps):
    from app import content
    page = k.c.get(f"/admin/review?kind={kind}", headers=AUTH).data.decode()
    for cap in caps:
        assert f'maxlength="{getattr(content, cap)}"' in page, cap


# --- photo removal ---

def _guest(k, choice):
    sid = k.session()
    k.drain()
    tok = k.sess(sid).token
    k.finish(sid)
    k.choose(sid, choice)
    k.drain()
    return tok


def _gone_everywhere(k, tok):
    assert k.keys(tok) == {f"p/{tok}"}
    assert tok not in k.album_page()
    assert "This photo has been deleted." in k.page(tok)
    assert not (k.cfg.data_dir / "photos" / tok).exists()
    assert not list((k.cfg.data_dir / "album").glob(f"*-{tok}-*.jpg"))


def test_admin_removes_album_photo(k):
    tok = _guest(k, "album")
    assert list((k.cfg.data_dir / "album").glob(f"*-{tok}-*.jpg"))
    page = k.c.get("/admin/photos", headers=AUTH).data.decode()
    assert f"/album/sekret-album-key-16/{tok}/dusty.jpg" in page and "data-confirm" in page
    r = post(k, "/admin/photo-delete", json={"token": tok})
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    k.drain()
    _gone_everywhere(k, tok)
    assert tok not in k.c.get("/admin/photos", headers=AUTH).data.decode()


def test_admin_removes_private_photo_from_reprints(k):
    tok = _guest(k, "done")
    page = k.c.get("/admin/reprints", headers=AUTH).data.decode()
    assert f"{{&#34;token&#34;: &#34;{tok}&#34;}}" in page and "data-confirm" in page
    assert f'<a href="{k.state.cloud.url(tok)}" target="_blank" rel="noopener noreferrer">View photo</a>' in page
    assert post(k, "/admin/photo-delete", json={"token": tok}).status_code == 200
    k.drain()
    _gone_everywhere(k, tok)


def test_reprints_without_photo_has_no_delete_button(k):
    k.finish(k.session(photo=False))
    page = k.c.get("/admin/reprints", headers=AUTH).data.decode()
    assert "photo-delete" not in page and "View photo" not in page


def test_photo_delete_validates(k):
    tok = _guest(k, "done")
    assert k.c.post("/admin/photo-delete", json={"token": tok}).status_code == 401
    for bad in ("x", "../" + tok[3:], 5, None, tok + "a"):
        r = post(k, "/admin/photo-delete", json={"token": bad})
        assert r.status_code == 400 and "error" in r.get_json(), bad
    r = post(k, "/admin/photo-delete", json={"token": "A" * 22})
    assert r.status_code == 404 and "error" in r.get_json()
    assert f"tmp/{tok}/original.jpg" in k.keys()  # the refusals removed nothing


def test_when_shows_local_date_and_time(k, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        assert admin.when("2026-11-15T02:05:09.123+00:00") == "Sat Nov 14, 9:05 PM"
        assert admin.when("2026-11-14T16:30:00+00:00") == "Sat Nov 14, 11:30 AM"
        assert admin.when("") == "" and admin.when(None) is None and admin.when("junk") == "junk"
        assert admin.when("2026-11-14T16:30:00+00:00", today_time_only=True) == "Sat Nov 14, 11:30 AM"  # not today
        now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        assert admin.when(now, today_time_only=True) == admin.when(now).split(", ", 1)[1]
        k.finish(k.session(photo=False))
        assert admin.when(k.state.names.badges()[0]["ts"]) in k.c.get("/admin/reprints", headers=AUTH).data.decode()
    finally:
        monkeypatch.undo()
        time.tzset()


def test_photo_delete_reports_cloud_failure(k, monkeypatch):
    tok = _guest(k, "album")

    def down(**kw):
        raise OSError("down")

    monkeypatch.setattr(k.s3, "delete_objects", down)
    r = post(k, "/admin/photo-delete", json={"token": tok})
    assert r.status_code == 502 and "error" in r.get_json()
