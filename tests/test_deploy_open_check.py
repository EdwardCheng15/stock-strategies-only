from pathlib import Path

PUSH = Path(__file__).parent.parent / "deploy" / "open-check" / "push.sh"


def test_push_excludes_web_and_protects_env():
    s = PUSH.read_text()
    assert "--exclude 'web/'" in s and "--exclude '.github/'" in s
    assert "chmod 600 .env" in s.split("rsync")[0]  # 上傳前就先在本機收緊權限


def test_timers_carry_taipei_timezone_and_setup_keeps_system_tz():
    d = PUSH.parent
    for t in ("open-check-0905.timer", "open-check-0930.timer"):
        assert "Asia/Taipei" in (d / t).read_text()
    assert "set-timezone" not in (d / "server_setup.sh").read_text()
