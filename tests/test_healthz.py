"""/healthz: a deep check (database, both FTS indexes, DATA_DIR) that stays unauthenticated and exposes
only ok, fts, a short reason, and the deployed commit (the first line of COMMIT beside app.py)."""
import sqlite3
from types import SimpleNamespace

import pytest

from conftest import A


SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture()
def c():
    return A.app.test_client()


@pytest.fixture(autouse=True)
def app_dir(monkeypatch, tmp_path):
    """Point APP_DIR at an empty folder, so "commit" is null unless a test writes COMMIT there (a copy of the
    tests installed beside the app would otherwise find the real one)."""
    d = tmp_path / "app"
    d.mkdir()
    monkeypatch.setattr(A, "APP_DIR", d)
    return d


def broken_copy(tmp_path, sql):
    """A copy of this module's database with `sql` run on it, and A.DB_PATH pointed there for the test."""
    dst = tmp_path / "cookbooks.db"
    src, out = sqlite3.connect(A.DB_PATH), sqlite3.connect(dst)
    src.backup(out)
    src.close()
    out.execute(sql)
    out.commit()
    out.close()
    return dst


def test_healthy_is_200_with_exactly_ok_and_fts(c):
    r = c.get("/healthz")  # no auth headers at all
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "fts": A.HAS_FTS, "commit": None}
    assert A.HAS_FTS  # the CI interpreters have FTS5, so this run really exercised the index checks


def test_without_fts5_it_is_still_healthy(c, monkeypatch):
    monkeypatch.setattr(A, "HAS_FTS", False)
    r = c.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "fts": False, "commit": None}


def test_unreadable_database_is_503_db(c, monkeypatch, tmp_path):
    bad = tmp_path / "cookbooks.db"
    bad.write_bytes(b"this is not a sqlite database " * 200)
    monkeypatch.setattr(A, "DB_PATH", bad)
    r = c.get("/healthz")
    assert r.status_code == 503
    assert r.get_json() == {"ok": False, "fts": False, "reason": "db", "commit": None}
    assert "not a database" not in r.get_data(as_text=True) and str(tmp_path) not in r.get_data(as_text=True)


def test_missing_fts_table_is_503_fts(c, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "DB_PATH", broken_copy(tmp_path, "DROP TABLE recipes_fts"))
    r = c.get("/healthz")
    assert r.status_code == 503
    assert r.get_json() == {"ok": False, "fts": False, "reason": "fts", "commit": None}


def test_missing_data_dir_is_503_data_dir(c, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "DATA_DIR", tmp_path / "gone")
    r = c.get("/healthz")
    assert r.status_code == 503
    assert r.get_json() == {"ok": False, "fts": True, "reason": "data-dir", "commit": None}  # the indexes did answer


def test_full_disk_is_503_data_dir(c, monkeypatch):
    monkeypatch.setattr(A.os, "statvfs", lambda p: SimpleNamespace(f_bavail=0))
    r = c.get("/healthz")
    assert r.status_code == 503 and r.get_json()["reason"] == "data-dir"


def test_failure_body_never_goes_beyond_ok_fts_reason_commit(c, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "DATA_DIR", tmp_path / "gone")
    assert set(c.get("/healthz").get_json()) == {"ok", "fts", "reason", "commit"}


def test_health_check_does_not_write_files(c):
    before = sorted(p.name for p in A.DATA_DIR.iterdir())
    for _ in range(3):
        assert c.get("/healthz").status_code == 200
    assert sorted(p.name for p in A.DATA_DIR.iterdir()) == before  # a public probe can't make the app write


def test_commit_is_the_first_line_of_COMMIT_read_per_request(c, app_dir):
    assert c.get("/healthz").get_json()["commit"] is None  # no COMMIT file
    other = "f" * 40
    (app_dir / "COMMIT").write_text(f"{SHA}\nexample/cookbook-collection\n")
    assert c.get("/healthz").get_json() == {"ok": True, "fts": A.HAS_FTS, "commit": SHA}
    (app_dir / "COMMIT").write_text(f"{other}\nexample/cookbook-collection\n")  # a deploy: no restart needed
    assert c.get("/healthz").get_json()["commit"] == other
    (app_dir / "COMMIT").write_text(SHA)  # no newline at the end
    assert c.get("/healthz").get_json()["commit"] == SHA


@pytest.mark.parametrize("bad", ["", "\n", "abc1234\n", SHA[:39] + "\n", SHA + "0\n", SHA.upper() + "\n", "g" * 40 + "\n",
                                 " " + SHA + "\n", SHA + " \n", SHA + "\r\n", f"example/cookbook-collection\n{SHA}\n",
                                 "\xff\xfe\n", "x" * 5000])
def test_commit_is_null_unless_it_is_40_lowercase_hex(c, app_dir, bad):
    (app_dir / "COMMIT").write_bytes(bad.encode("latin-1"))
    r = c.get("/healthz")
    assert r.status_code == 200 and r.get_json()["commit"] is None


def test_commit_is_null_when_COMMIT_is_not_a_file(c, app_dir):
    (app_dir / "COMMIT").mkdir()
    r = c.get("/healthz")
    assert r.status_code == 200 and r.get_json()["commit"] is None


def test_commit_needs_no_login_and_is_reported_when_unhealthy(c, app_dir, monkeypatch, tmp_path):
    (app_dir / "COMMIT").write_text(SHA + "\n")
    r = c.get("/healthz", headers={"Cf-Ray": "x"})  # through Cloudflare, without an Access token
    assert r.status_code == 200 and r.get_json()["commit"] == SHA
    # a 503 with the right commit still tells the deployer which release is running
    monkeypatch.setattr(A, "DATA_DIR", tmp_path / "gone")
    r = c.get("/healthz")
    assert r.status_code == 503
    assert r.get_json() == {"ok": False, "fts": True, "reason": "data-dir", "commit": SHA}
