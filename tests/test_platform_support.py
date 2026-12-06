"""Real-process lease checks, intended to run on macOS, Linux and Windows CI."""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from video_agent import platform_support as platform

ROOT = Path(__file__).resolve().parents[1]


def try_child_lock(path, exclusive):
    script = """
import sys
from video_agent import platform_support as p
with open(sys.argv[1], 'a+b') as f:
    try:
        p.flock(f, (p.LOCK_EX if sys.argv[2] == 'exclusive' else p.LOCK_SH) | p.LOCK_NB)
    except BlockingIOError:
        sys.exit(42)
"""
    return subprocess.run(
        [sys.executable, "-B", "-c", script, str(path), "exclusive" if exclusive else "shared"],
        cwd=ROOT, timeout=15, check=False,
    ).returncode


def wait_file(path, timeout=10):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() >= deadline:
            raise AssertionError(f"Timed out waiting for {path.name}")
        time.sleep(0.02)


def test_shared_readers_exclude_writers_and_close_releases_lease(tmp_path):
    path = tmp_path / "lease.lock"
    with path.open("a+b") as first:
        platform.flock(first, platform.LOCK_SH)
        assert try_child_lock(path, exclusive=False) == 0
        assert try_child_lock(path, exclusive=True) == 42
    assert try_child_lock(path, exclusive=True) == 0


def test_exclusive_lease_excludes_readers_and_downgrade_allows_them(tmp_path):
    path = tmp_path / "lease.lock"
    with path.open("a+b") as writer:
        platform.flock(writer, platform.LOCK_EX)
        assert try_child_lock(path, exclusive=False) == 42
        platform.flock(writer, platform.LOCK_SH)
        assert try_child_lock(path, exclusive=False) == 0
        assert try_child_lock(path, exclusive=True) == 42
        platform.flock(writer, platform.LOCK_UN)
        assert try_child_lock(path, exclusive=True) == 0


def test_path_lease_mode_acknowledges_only_after_lock_is_acquired(tmp_path):
    path, ready = tmp_path / "lease.lock", tmp_path / "ready"
    parser = argparse.ArgumentParser()
    platform.add_lease_arguments(parser)
    args = parser.parse_args(["--lock-file", str(path), "--ready-file", str(ready)])
    fd = platform.acquire_child_lease(args)
    try:
        assert ready.read_text() == str(os.getpid())
        assert not os.get_inheritable(fd)
        assert try_child_lock(path, exclusive=True) == 42
    finally:
        os.close(fd)
    assert try_child_lock(path, exclusive=True) == 0


def test_detached_worker_keeps_lease_after_launcher_exits(tmp_path):
    lease, ready, stop = (tmp_path / name for name in ("runner.lock", "running", "stop"))
    child_script = """
import argparse,os,time
from pathlib import Path
from video_agent import platform_support as p
parser=argparse.ArgumentParser()
parser.add_argument('--running')
parser.add_argument('--stop')
p.add_lease_arguments(parser)
args=parser.parse_args()
fd=p.acquire_child_lease(args)
try:
    Path(args.running).write_text('running')
    deadline=time.monotonic()+15
    while not Path(args.stop).exists() and time.monotonic()<deadline:
        time.sleep(.02)
finally:
    os.close(fd)
"""
    launcher_script = """
import subprocess,sys
from pathlib import Path
from video_agent import platform_support as p
with Path(sys.argv[1]).open('a+b') as lease:
    p.flock(lease,p.LOCK_EX)
    p.spawn_with_lease([sys.executable,'-B','-c',sys.argv[4],'--running',sys.argv[2],
        '--stop',sys.argv[3]],lease,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)
"""
    try:
        subprocess.run(
            [sys.executable, "-B", "-c", launcher_script, str(lease), str(ready), str(stop), child_script],
            cwd=ROOT, check=True, timeout=35,
        )
        wait_file(ready)
        assert try_child_lock(lease, exclusive=True) == 42
    finally:
        stop.touch()
    deadline = time.monotonic() + 10
    while try_child_lock(lease, exclusive=True) == 42:
        if time.monotonic() >= deadline:
            pytest.fail("Detached worker did not release its lease after finishing")
        time.sleep(0.02)


def test_parent_monitor_accepts_current_parent_and_optional_parent():
    parent = platform.ParentProcess(os.getppid())
    try:
        assert parent.alive()
    finally:
        parent.close()
    optional = platform.ParentProcess(None)
    try:
        assert optional.alive()
    finally:
        optional.close()


def test_open_file_check_refuses_an_existing_reader(tmp_path):
    path = tmp_path / "protected.sqlite3"
    path.write_bytes(b"not deleted")
    with path.open("rb"):
        with pytest.raises(RuntimeError, match="open in another process"):
            platform.assert_files_closed([path])
    platform.assert_files_closed([path])
    assert path.read_bytes() == b"not deleted"


def test_detached_python_child_uses_utf8_without_mutating_parent_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONUTF8", "0")
    script = """
import argparse,json,os
from video_agent import platform_support as p
parser=argparse.ArgumentParser()
p.add_lease_arguments(parser)
args=parser.parse_args()
fd=p.acquire_child_lease(args)
try:
    print(json.dumps({'encoding':os.environ['PYTHONUTF8'],'name':'Русская дорожка'},ensure_ascii=False))
finally:
    os.close(fd)
"""
    with (tmp_path / "lease.lock").open("a+b") as lease:
        platform.flock(lease, platform.LOCK_EX)
        child = platform.spawn_with_lease(
            [sys.executable, "-B", "-c", script], lease,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        output, error = child.communicate(timeout=15)
    assert child.returncode == 0, error.decode("utf-8", errors="replace")
    assert '"encoding": "1"' in output.decode("utf-8")
    assert "Русская дорожка" in output.decode("utf-8")
    assert os.environ["PYTHONUTF8"] == "0"


@pytest.mark.skipif(not hasattr(os, "makedev"), reason="Linux procfs device identifiers need makedev")
def test_proc_check_refuses_mapping_after_descriptor_is_closed(tmp_path):
    process = tmp_path / "123"
    process.mkdir()
    (process / "fd").mkdir()
    mappings = process / "maps"
    mappings.write_text("1000-2000 r--p 00000000 00:00 42 /weights.safetensors\n")
    with pytest.raises(RuntimeError, match="open in another process"):
        platform._proc_assert_files_closed(tmp_path, {(0, 42)})
    mappings.write_text("1000-2000 rw-p 00000000 00:00 0 [heap]\n")
    platform._proc_assert_files_closed(tmp_path, {(0, 42)})
