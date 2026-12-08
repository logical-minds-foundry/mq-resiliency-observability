from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from mqro.collectors import base

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_metric_line_formats_labels_and_value() -> None:
    line = base.metric_line("cluster_nha_quorum", {"node": "n1", "member": "m1"}, 3)
    assert line == 'cluster_nha_quorum{node="n1",member="m1"} 3'


def test_metric_line_with_no_labels() -> None:
    assert base.metric_line("up", {}, 1) == "up{} 1"


def test_last_write_lines_one_per_fresh_source() -> None:
    lines = base.last_write_lines("n1", ("nativeha_x", "nativeha_g"), 1781455000)
    assert lines == [
        'cluster_state_last_write_timestamp{node="n1",source="nativeha_x"} 1781455000',
        'cluster_state_last_write_timestamp{node="n1",source="nativeha_g"} 1781455000',
    ]


def test_last_write_lines_empty_when_nothing_fresh() -> None:
    # a source that went STALE must never republish its timestamp — no fresh sources, no lines
    assert base.last_write_lines("n1", (), 1781455000) == []


def test_probe_returns_stdout_on_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: subprocess.CompletedProcess(c, 0, "out\n", ""),
    )
    assert base.probe(["dspmq"], timeout=3) == "out\n"


def test_probe_returns_none_on_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: subprocess.CompletedProcess(c, 1, "", "boom"),
    )
    assert base.probe(["dspmq"], timeout=3) is None


def test_probe_returns_none_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(c, k["timeout"])),
    )
    assert base.probe(["dspmq"], timeout=3) is None


def test_probe_returns_none_on_oserror(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: (_ for _ in ()).throw(OSError("no dspmq")),
    )
    assert base.probe(["dspmq"], timeout=3) is None


def test_probe_ignore_rc_returns_stdout_on_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    # `systemctl is-active` exits non-zero for an inactive unit, but its stdout is the real state;
    # ignore_rc keeps that reading (down != probe-failed). Default (ignore_rc=False) still -> None.
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: subprocess.CompletedProcess(c, 3, "inactive\n", ""),
    )
    assert base.probe(["systemctl"], timeout=2) is None
    assert base.probe(["systemctl"], timeout=2, ignore_rc=True) == "inactive\n"


def test_probe_ignore_rc_still_returns_none_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    # ignore_rc suppresses the exit code, NOT a timeout: an unreachable probe is still STALE, never
    # mistaken for a down reading.
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(c, k["timeout"])),
    )
    assert base.probe(["systemctl"], timeout=2, ignore_rc=True) is None


def test_probe_merge_stderr_folds_stderr_into_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    # rdqmstatus writes its whole report to STDERR when run non-interactively (no TTY, as under
    # the systemd timer), so its probe MUST merge stderr into stdout or the parse sees an empty
    # string; crm_mon/drbdsetup write clean stdout, so the default keeps the streams separate.
    seen: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.clear()
        seen.update(kwargs)
        return subprocess.CompletedProcess(cmd, 0, "Node:  rdqm-a1\n", None)

    monkeypatch.setattr(base.subprocess, "run", fake_run)
    out = base.probe(["/opt/mqm/bin/rdqmstatus"], timeout=3, merge_stderr=True)
    assert out == "Node:  rdqm-a1\n"
    assert seen.get("stderr") is subprocess.STDOUT  # rdqmstatus: stderr folded into stdout
    base.probe(["crm_mon"], timeout=3)  # default: keep streams separate (clean XML)
    assert seen.get("stderr") is subprocess.PIPE


def test_probe_merge_stderr_still_none_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    # merge_stderr changes only where stderr goes, not the STALE contract: a timeout still -> None.
    monkeypatch.setattr(
        base.subprocess,
        "run",
        lambda c, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(c, k["timeout"])),
    )
    assert base.probe(["rdqmstatus"], timeout=3, merge_stderr=True) is None


def test_write_textfile_is_atomic_and_cleans_up_tmp(tmp_path: Path) -> None:
    out = tmp_path / "state.prom"
    base.write_textfile(out, "hello\n")
    assert out.read_text() == "hello\n"
    assert not (tmp_path / "state.prom.tmp").exists()  # temp file renamed away, not left behind


def test_write_textfile_overwrites_existing(tmp_path: Path) -> None:
    out = tmp_path / "state.prom"
    base.write_textfile(out, "first\n")
    base.write_textfile(out, "second\n")
    assert out.read_text() == "second\n"
