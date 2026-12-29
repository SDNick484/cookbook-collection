"""Small copies of the covers (/covers-small/<file>): made on first request, kept beside covers/, never enlarged.

The assertions count bytes, pixels and resizes, never time.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
import app as A  # noqa: E402

CF = {"Cf-Ray": "abc", "Cf-Connecting-Ip": "203.0.113.9"}


@pytest.fixture()
def c():
    return A.app.test_client()


@pytest.fixture()
def resizes(monkeypatch):
    """The names of the files Pillow was asked to shrink."""
    calls, real = [], Image.Image.thumbnail

    def thumbnail(img, *args, **kwargs):
        calls.append(img.size)
        return real(img, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "thumbnail", thumbnail)
    return calls


def picture(w, h, fmt="JPEG", **save):
    """Noise, so the file is large and compresses badly, like the worst real cover."""
    buf = io.BytesIO()
    Image.frombytes("RGB", (w, h), os.urandom(w * h * 3)).save(buf, fmt, **save)
    return buf.getvalue()


def put(name, raw):
    (A.COVER_DIR / name).write_bytes(raw)
    return name


def small_dir():
    return A.COVER_DIR.parent / "covers-small"


def made():
    """The files in the small-copy folder, apart from the lock."""
    return sorted(p.name for p in small_dir().glob("*") if p.name != ".lock") if small_dir().is_dir() else []


def size_of(data):
    return Image.open(io.BytesIO(data)).size


def new_book(c, title):
    return c.post("/admin/api/books", json={"title": title}).json["id"]


def upload(c, book_id, raw):
    r = c.post(f"/admin/api/books/{book_id}/cover", data={"file": (io.BytesIO(raw), "c.jpg")},
               content_type="multipart/form-data")
    assert r.status_code == 200, r.json
    return r.json["cover"]


def test_small_copy_of_a_large_cover_is_small(c):
    raw = picture(800, 1200, quality=85)
    put("large.jpg", raw)
    r = c.get("/covers-small/large.jpg")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert size_of(r.data) == (240, 360)
    assert len(r.data) < 60_000 < len(raw) / 5
    assert r.cache_control.max_age >= c.get("/covers/large.jpg").cache_control.max_age


def test_second_request_does_not_resize_again(c, resizes):
    put("twice.jpg", picture(800, 1200))
    first = c.get("/covers-small/twice.jpg").data
    assert len(resizes) == 1
    assert c.get("/covers-small/twice.jpg").data == first
    assert len(resizes) == 1


def test_crowd_of_first_requests_resizes_once(resizes):
    put("crowd.jpg", picture(800, 1200))
    gate, got = threading.Barrier(8), []

    def ask():
        client = A.app.test_client()
        gate.wait()
        got.append(client.get("/covers-small/crowd.jpg").data)

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(resizes) == 1
    assert len(got) == 8 and len(set(got)) == 1 and size_of(got[0]) == (240, 360)


def test_jpeg_is_decoded_at_reduced_size(c, resizes):
    put("draft.jpg", picture(800, 1200))
    c.get("/covers-small/draft.jpg")
    assert resizes == [(400, 600)]  # draft() halved it before anything was held in memory at full size


def test_small_original_is_sent_as_it_is(c, resizes):
    raw = picture(120, 180)
    put("little.jpg", raw)
    r = c.get("/covers-small/little.jpg")
    assert r.status_code == 200 and r.data == raw
    assert resizes == [] and "little.jpg.jpg" not in made()


def test_png_cover_gets_a_jpeg_copy(c):
    put("imported.png", picture(600, 900, "PNG"))
    r = c.get("/covers-small/imported.png")
    assert r.mimetype == "image/jpeg" and size_of(r.data) == (240, 360)


def test_exif_turned_cover_is_shrunk_upright(c):
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways: 1200x800 on disk, 800x1200 on screen
    put("turned.jpg", picture(1200, 800, exif=exif))
    assert size_of(c.get("/covers-small/turned.jpg").data) == (240, 360)


def test_damaged_cover_falls_back_to_the_original(c):
    for name, raw in (("broken.jpg", b"not an image at all"), ("cut.jpg", picture(800, 1200)[:2000])):
        put(name, raw)
        r = c.get(f"/covers-small/{name}")
        assert r.status_code == 200 and r.data == raw, name
        assert f"{name}.jpg" not in made()
    assert not [n for n in made() if n.endswith(".tmp")]


def test_unwritable_copy_folder_falls_back_to_the_original(c, monkeypatch):
    raw = picture(800, 1200)
    put("nowrite.jpg", raw)

    def refuse(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(A.os, "replace", refuse)
    r = c.get("/covers-small/nowrite.jpg")
    assert r.status_code == 200 and r.data == raw
    assert "nowrite.jpg.jpg" not in made() and not [n for n in made() if n.endswith(".tmp")]


@pytest.mark.parametrize("name", [
    "no-such.jpg", "..", "../cookbooks.db", "..%2Fcookbooks.db", "%2e%2e/secret.jpg", "sub/inside.jpg",
    "/etc/hostname", "..%5Ccookbooks.db", ".lock", "a%00b.jpg", "x" * 300 + ".jpg",
])
def test_bad_or_missing_name_is_404_and_writes_nothing(c, name):
    (A.COVER_DIR / "sub").mkdir(exist_ok=True)
    put("sub/inside.jpg", picture(800, 1200))
    (A.COVER_DIR.parent / "secret.jpg").write_bytes(picture(800, 1200))
    before = sorted(str(p) for p in A.COVER_DIR.parent.rglob("*"))
    assert c.get(f"/covers-small/{name}", follow_redirects=True).status_code == 404
    assert sorted(str(p) for p in A.COVER_DIR.parent.rglob("*")) == before


def test_same_access_rules_as_covers(c):
    put("who.jpg", picture(800, 1200))
    for headers in ({}, CF):  # a LAN editor, and an anonymous visitor through the tunnel
        for path in ("who.jpg", "missing.jpg"):
            full = c.get(f"/covers/{path}", headers=headers, environ_base={"REMOTE_ADDR": "203.0.113.9"})
            small = c.get(f"/covers-small/{path}", headers=headers, environ_base={"REMOTE_ADDR": "203.0.113.9"})
            assert small.status_code == full.status_code, (headers, path)
            assert small.headers["X-Content-Type-Options"] == "nosniff"


def test_replacing_a_cover_removes_its_copy(c):
    bid = new_book(c, "Replaced Cover Book")
    old = upload(c, bid, picture(800, 1200))
    c.get(f"/covers-small/{old}")
    assert f"{old}.jpg" in made()
    upload(c, bid, picture(800, 1200))
    assert f"{old}.jpg" not in made()
    assert c.get(f"/covers-small/{old}").status_code == 404


def test_deleting_a_book_removes_the_copy(c):
    bid = new_book(c, "Deleted Cover Book")
    name = upload(c, bid, picture(800, 1200))
    c.get(f"/covers-small/{name}")
    assert f"{name}.jpg" in made()
    assert c.delete(f"/admin/api/books/{bid}").status_code == 200
    assert f"{name}.jpg" not in made()


def test_undoing_an_added_book_removes_the_copy(c):
    bid = new_book(c, "Undone Cover Book")
    name = upload(c, bid, picture(800, 1200))
    c.get(f"/covers-small/{name}")
    change = next(x for x in c.get("/admin/api/changes").json["changes"] if "Undone Cover Book" in json.dumps(x))
    assert c.post(f"/admin/api/changes/{change['id']}/undo", json={}).status_code == 200
    assert not (A.COVER_DIR / name).exists() and f"{name}.jpg" not in made()


def test_backup_leaves_the_copies_out_and_originals_alone_are_enough(c, tmp_path):
    lib = tmp_path / "lib"
    app_dir = lib / "cookbooks"
    (app_dir / "covers").mkdir(parents=True)
    (app_dir / "covers" / "kept.jpg").write_bytes(picture(800, 1200))
    (app_dir / "covers-small").mkdir()
    (app_dir / "covers-small" / "kept.jpg.jpg").write_bytes(b"copy")
    target = tmp_path / "nas"
    target.mkdir()
    env = dict(os.environ, LIB_DIR=str(lib), LOCAL_DIR=str(tmp_path / "local"), BACKUP_TARGET=str(target),
               LOG=str(tmp_path / "ops.log"), OPS_CONF=str(tmp_path / "none"), NOTIFY=str(tmp_path / "none"),
               STATE_DIR=str(tmp_path / "state"))
    subprocess.run(["sh", str(ROOT / "ops" / "app-backup")], env=env, check=True)
    assert [p.name for p in (target / "files" / "cookbooks").iterdir()] == ["covers"]
    # a restored data folder has covers/ only: the copy is made again when it is asked for
    put("restored.jpg", (target / "files" / "cookbooks" / "covers" / "kept.jpg").read_bytes())
    assert size_of(c.get("/covers-small/restored.jpg").data) == (240, 360)
