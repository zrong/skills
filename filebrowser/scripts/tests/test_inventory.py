import json
from pathlib import Path

import httpx
import pytest
from filebrowser_transfer.cli import main
from filebrowser_transfer.filebrowser import FileBrowserClient, FileBrowserError
from filebrowser_transfer.inventory import diff
from filebrowser_transfer.models import FileBrowserSourceConfig, SecretValue


def test_checks(tmp_path: Path) -> None:
    cfg = FileBrowserSourceConfig("main", "https://example.test", SecretValue(direct="test"))
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/resources"
        path = request.url.params["path"]
        calls.append(path)
        if path == "/":
            return httpx.Response(
                200, json={"folders": [{"name": "子/"}], "files": [{"name": "a.mp4", "size": 1}]}
            )
        if path == "/子":
            return httpx.Response(200, json={"files": [{"name": "b.mp4"}]})
        assert request.url.params["checksum"] == "sha256"
        if path == "/bad":
            return httpx.Response(200, json={"checksums": {"sha256": "garbage"}})
        return httpx.Response(200, json={"checksums": {"sha256": "A" * 64}})

    with FileBrowserClient(cfg, transport=httpx.MockTransport(handle)) as c:
        report = c.inventory("/", recursive=True, checksum="sha256")
        assert len(calls) == 4
        assert report["complete"]
        assert c.verify("/a.mp4", "a" * 64)
        assert not c.verify("/a.mp4", "b" * 64)
        with pytest.raises(FileBrowserError):
            c.checksum("/bad")
    path = tmp_path / "a.json"
    path.write_text(json.dumps(report))
    assert diff(path, path)["same"] == ["a.mp4", "子/b.mp4"]
    assert main(["--non-interactive", "diff", "--left", str(path), "--right", str(path)]) == 0
    report["complete"] = False
    path.write_text(json.dumps(report))
    with pytest.raises(FileBrowserError):
        diff(path, path)


def test_partial_and_unsafe() -> None:
    cfg = FileBrowserSourceConfig("main", "https://example.test", SecretValue(direct="test"))

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.params["path"]
        if path == "/":
            return httpx.Response(200, json={"files": [{"name": "a"}]})
        if path == "/a":
            return httpx.Response(403)
        return httpx.Response(200, json={"files": [{"name": "../a"}]})

    with FileBrowserClient(cfg, transport=httpx.MockTransport(handle)) as c:
        assert not c.inventory("/", checksum="sha256")["complete"]
        with pytest.raises(FileBrowserError):
            c.inventory("/unsafe")


def test_cli_without_storage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from unittest.mock import patch

    config = tmp_path / "config.toml"
    config.write_text(
        '[filebrowser.sources.main]\nbase_url="http://example.test"\n'
        'source="folder"\napi_key="fixture"\n'
    )
    args = ["--non-interactive", "--config", str(config)]
    with (
        patch("filebrowser_transfer.cli.CliObjectStorageGateway") as storage,
        patch.object(FileBrowserClient, "list_sources", return_value=[{"name": "folder"}]),
        patch.object(FileBrowserClient, "info", return_value={"checksums": {"sha256": "a" * 64}}),
    ):
        assert main([*args, "doctor", "--online", "--path", "/", "--json"]) == 0
        assert '"tls_verified": false' in capsys.readouterr().out
        assert main([*args, "checksum", "--path", "/clip", "--json"]) == 0
        assert "a" * 64 in capsys.readouterr().out
        assert main([*args, "verify", "--path", "/clip", "--sha256", "b" * 64]) == 1
        storage.assert_not_called()


@pytest.mark.parametrize(("code", "attempts"), [(403, 1), (404, 1), (503, 2)])
def test_retry_only_transient(code: int, attempts: int) -> None:
    from unittest.mock import patch

    cfg = FileBrowserSourceConfig("main", "https://example.test", SecretValue(direct="test"))
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(code)

    with (
        FileBrowserClient(cfg, transport=httpx.MockTransport(handle)) as c,
        patch("filebrowser_transfer.filebrowser.time.sleep"),
        pytest.raises(FileBrowserError),
    ):
        c.checksum("/clip.mp4")
    assert calls == attempts
