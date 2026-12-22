"""Errors saved to result files must not name the Docker host. Run: uv run --with pytest pytest bench/realrun"""

import run_real


def test_ssh_and_docker_errors_lose_the_address(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "ssh://dev@box-7.example.net:2222")
    for error in (
        "dev@box-7.example.net: Permission denied (publickey).",
        "error during connect: Get \"http://docker.example.com/v1.47/x\": command [ssh -l dev -- box-7.example.net docker]",
        "ssh: connect to host box-7.example.net port 2222: Connection refused",
        "ssh: Could not resolve hostname box-8: nodename nor servname provided",
        "Connection closed by 203.0.113.9 port 22",
        "Connection closed by authenticating user dev other.example.org port 22",
        "context instabox-box-7: lost",
        "ssh://root@other.example.org: lost",
    ):
        clean = run_real.redact(error)
        for secret in ("box-7", "box-8", "203.0.113.9", "dev@", "root@", "other.example"):
            assert secret not in clean, clean


def test_other_errors_stay_readable(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    text = "Traceback: KeyError 'B5' in ~/Documents/sales.xlsx (24.2)"
    assert run_real.redact(text) == text
