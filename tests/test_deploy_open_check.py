from pathlib import Path

PUSH = Path(__file__).parent.parent / "deploy" / "open-check" / "push.sh"


def test_push_excludes_web_and_protects_env():
    s = PUSH.read_text()
    assert "--exclude 'web/'" in s and "--exclude '.github/'" in s
    assert "chmod 600 .env" in s.split("rsync")[0]  # 上傳前就先在本機收緊權限
