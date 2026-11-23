"""The one-time hand-over of browser settings from Athena's old address (athena/carryover.py)."""

from __future__ import annotations

import socket
import urllib.error
import urllib.request

import pytest

from athena import carryover, config


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, ""


def test_page_points_at_the_new_address_and_only_moves_athena_keys():
    html = carryover.page_html("http://127.0.0.1:8770/").decode("utf-8")
    assert '"http://127.0.0.1:8770/"' in html
    assert '"athena-"' in html
    assert "location.replace(target)" in html
    assert "#restore=" in html


def test_page_escapes_the_address_so_it_cannot_end_the_script():
    html = carryover.page_html("http://x/</script><script>alert(1)//").decode("utf-8")
    assert "</script><script>alert" not in html
    assert "\\u003c/script>" in html


def test_serves_once_writes_the_flag_and_frees_the_port(data_dir):
    hand_over = carryover.start("app", new_url="http://127.0.0.1:8770/", port=0, timeout_s=5)
    assert hand_over is not None
    assert _get(hand_over.url + "favicon.ico")[0] == 404
    assert not hand_over.served.is_set()
    status, body = _get(hand_over.url)
    assert status == 200 and "Moving Athena" in body
    assert hand_over.wait() is True
    assert "http://127.0.0.1:8770/" in carryover.flag_path("app").read_text(encoding="utf-8")
    with pytest.raises(OSError):
        urllib.request.urlopen(hand_over.url, timeout=1)


def test_does_nothing_once_moved(data_dir):
    carryover.flag_path("app").write_text("done", encoding="utf-8")
    assert carryover.start("app", port=0) is None


def test_launchers_move_separately(data_dir):
    carryover.flag_path("app").write_text("done", encoding="utf-8")
    hand_over = carryover.start("browser", port=0, timeout_s=1)
    assert hand_over is not None
    assert hand_over.wait() is False  # nobody opened it: times out, no flag, retried next launch
    assert not carryover.flag_path("browser").exists()


def test_skips_when_the_old_port_is_busy(data_dir):
    with socket.socket() as busy:
        busy.bind((config.HOST, 0))
        busy.listen()
        assert carryover.start("app", port=busy.getsockname()[1]) is None


def test_skips_when_athena_is_back_on_the_old_port(data_dir, monkeypatch):
    monkeypatch.setattr(config, "PORT", config.LEGACY_PORT)
    assert carryover.start("app", port=0) is None
