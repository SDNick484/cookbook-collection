"""The app is shipped two ways: the one-file installer (installer/build.sh) and a release built for ha-deploy
(deploy/build.sh, named by deploy/app.toml). Both copy the files listed in deploy/release-files, so a new module
cannot reach one and miss the other. These tests keep that list complete and the two descriptions of the system
side (the installer and the manifest) in step."""
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def release_files():
    lines = (ROOT / "deploy" / "release-files").read_text().splitlines()
    return [l.strip() for l in lines if l.strip() and not l.startswith("#")]


def top_level_modules():
    """Tracked *.py files at the top of the repo (every one is part of the app); all of them outside git."""
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=ROOT, capture_output=True, check=True).stdout
        names = [p for p in out.decode().split("\0") if p and "/" not in p]
    except (OSError, subprocess.CalledProcessError):
        names = []
    return sorted(names or (p.name for p in ROOT.glob("*.py")))


def manifest():
    return tomllib.loads((ROOT / "deploy" / "app.toml").read_text())


def test_every_top_level_module_is_shipped():
    listed = release_files()
    modules = top_level_modules()
    assert "app.py" in modules and len(modules) > 10
    assert [m for m in modules if m not in listed] == []
    assert {"seed.json", "static", "ops"} <= set(listed)  # the seed, the page, and the ops scripts the installer installs
    assert len(listed) == len(set(listed))


def test_every_listed_path_exists_and_stays_inside_the_repo():
    for f in release_files():
        assert "/" not in f and not f.startswith("."), f  # copied by name into the top of a release
        assert (ROOT / f).exists(), f
        assert f not in ("COMMIT", ".ha-deploy", "current", "releases"), f  # the deployer's own names


def test_both_build_scripts_read_the_list_and_keep_none_of_their_own():
    for script in ("installer/build.sh", "deploy/build.sh"):
        text = (ROOT / script).read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        assert "done < deploy/release-files" in code, script
        assert not re.search(r"\b\w+\.py\b", code), f"{script} names a module itself"
        assert "seed.json" not in code and " static" not in code, script


def test_the_release_build_never_writes_COMMIT():
    code = "\n".join(l for l in (ROOT / "deploy" / "build.sh").read_text().splitlines() if not l.lstrip().startswith("#"))
    assert "COMMIT" not in code  # ha-deploy stamps the release; a build that wrote one would be refused


def test_manifest_packages_are_the_installers():
    head = (ROOT / "installer" / "setup-head.sh").read_text()
    adds = re.findall(r"^apk add --no-cache (.+?) >/dev/null$", head, re.M)
    assert len(adds) == 1
    assert sorted(manifest()["apk_packages"]) == sorted(adds[0].split())


def test_manifest_names_the_tracked_init_script_and_build():
    m = manifest()
    assert m["schema"] == 1 and m["service_user"] == "cookbooks" and m["services"] == ["cookbooks"]
    assert m["init_scripts"] == {"cookbooks": "deploy/cookbooks.initd"}
    assert m["build"] == ["sh", "deploy/build.sh"] and (ROOT / "deploy" / "build.sh").is_file()
    assert m["data_dirs"] == ["/var/lib/cookbooks"]
    assert "migrate" not in m
    # the ops jobs are root's and stay the installer's; the only cron job is the app's own price check
    assert m["cron"] == [{"name": "check-prices", "period": "daily", "script": "deploy/check-prices.sh"}]
    assert (ROOT / "deploy" / "check-prices.sh").stat().st_mode & 0o111
    for p in m["ignore_paths"]:
        assert (ROOT / p).exists(), p
        assert p not in release_files() and not p.startswith("deploy"), p  # never ignore what a release is made of


def test_init_script_runs_from_current_when_it_exists():
    initd = (ROOT / "deploy" / "cookbooks.initd").read_text()
    assert initd.startswith("#!/sbin/openrc-run\n")
    assert "if [ -e /opt/cookbooks/current ]; then" in initd
    assert "--chdir ${cookbooks_dir} " in initd and "--chdir /opt" not in initd
    head = (ROOT / "installer" / "setup-head.sh").read_text()
    assert 'install -m 755 "$APP_DIR/deploy/cookbooks.initd" /etc/init.d/cookbooks' in head
    assert "openrc-run" not in head  # no second, inline copy of the init script
