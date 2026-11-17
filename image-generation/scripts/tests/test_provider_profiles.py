from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest

from imggen import agent_config, config
from imggen.adapters.gemini import GeminiAdapter
from imggen.cli import main
from imggen.config import get_endpoint_config
from imggen.models import CapabilityError, ConfigError, ImageRequest
from imggen.service import validate_request


@pytest.fixture
def example_config(monkeypatch):
    monkeypatch.setenv("IMAGE_API_KEY", "test-example-key")
    return config.load_config(config.CONFIG_EXAMPLE_PATH)


def test_two_endpoints_explicitly_share_one_provider_credential(example_config):
    first = get_endpoint_config("example", "openai", config=example_config)
    second = get_endpoint_config("example", "gemini", config=example_config)
    assert first.api_key == second.api_key == "test-example-key"
    assert set(first.models) | set(second.models) == {
        "gpt-image-2.6",
        "nana-banana-2.1",
    }
    assert first.api_key not in repr(first)
    with pytest.raises(ConfigError, match="未被 endpoint"):
        first.resolve_model("openai/gpt-image-2.6-sunburst", "generate")


@pytest.mark.parametrize(
    "field,value", [("image_size", "512"), ("aspect_ratio", "7:6")]
)
def test_nana_invalid_dimensions_rejected_before_network(example_config, field, value):
    endpoint = get_endpoint_config("example", "gemini", config=example_config)
    with pytest.raises(CapabilityError, match=field):
        validate_request(
            ImageRequest(
                operation="generate",
                prompt="draw",
                model=endpoint.resolve_model(None, "generate"),
                **{field: value},
            )
        )


def test_gemini_group_path_and_thought_images(example_config, monkeypatch):
    endpoint = get_endpoint_config("example", "gemini", config=example_config)
    adapter = GeminiAdapter(endpoint)

    def respond(request):
        assert (
            request.url.path
            == "/v1beta/models/REPLACE_WITH_NANO_BANANA_API_MODEL:generateContent"
        )
        body = json.loads(request.content)
        assert body["generationConfig"]["imageConfig"] == {
            "aspectRatio": "16:9",
            "imageSize": "2K",
        }
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "thought": True,
                                    "inlineData": {
                                        "data": base64.b64encode(b"draft").decode()
                                    },
                                },
                                {
                                    "inlineData": {
                                        "data": base64.b64encode(b"final").decode(),
                                        "mimeType": "image/png",
                                    }
                                },
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(
        adapter, "_client", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    result = adapter.execute(
        ImageRequest(
            operation="generate",
            prompt="draw",
            model=endpoint.resolve_model(None, "generate"),
            aspect_ratio="16:9",
            image_size="2K",
        )
    )
    assert [a.data for a in result] == [b"final"]


def test_global_config_fallback_and_explicit_missing(tmp_path, monkeypatch):
    work, skill = tmp_path / "work", tmp_path / "skill"
    work.mkdir()
    skill.mkdir()
    global_path = tmp_path / "global.toml"
    global_path.write_text("[image-generation]\n")
    monkeypatch.chdir(work)
    monkeypatch.delenv("IMAGEGEN_CONFIG", raising=False)
    monkeypatch.setattr(config, "SKILL_DIR", skill)
    monkeypatch.setattr(agent_config, "DEFAULT_GLOBAL_CONFIG", global_path)
    monkeypatch.setattr(agent_config, "find_git_root", lambda _: None)
    assert config.find_config() == global_path
    with pytest.raises(FileNotFoundError):
        config.find_config(tmp_path / "missing.toml")


@pytest.mark.parametrize("dry_run", [True, False])
def test_cli_transparency_checks_filename_before_network(
    example_config, monkeypatch, tmp_path, capsys, dry_run
):
    monkeypatch.setenv("IMAGE_API_KEY", "test-example-key")
    monkeypatch.setattr(
        "imggen.cli.execute",
        lambda *a, **kw: pytest.fail("invalid output reached network"),
    )
    code = main(
        [
            "generate",
            "draw",
            "--config",
            str(config.CONFIG_EXAMPLE_PATH),
            "--background",
            "transparent",
            "--out",
            str(tmp_path / "bad.jpg"),
            "--non-interactive",
        ]
        + (["--dry-run"] if dry_run else [])
    )
    assert code == 2
    assert "alpha" in capsys.readouterr().err
    assert not (tmp_path / "bad.jpg").exists()


@pytest.mark.parametrize("protocol", ["openai", "gemini", "seedream"])
@pytest.mark.parametrize("operation", ["generate", "edit"])
def test_unknown_model_alias_uses_configured_protocol(
    example_config, protocol, operation, monkeypatch, tmp_path
):
    from imggen.adapters.openai import OpenAIAdapter
    from imggen.adapters.seedream import SeedreamAdapter
    from PIL import Image

    monkeypatch.setenv("SEEDREAM_API_KEY", "test-seedream-key")
    section = example_config["image-generation"]
    provider = section["providers"].pop("example")
    section["providers"]["another-service"] = provider
    raw = provider["endpoints"][protocol]
    policy = next(iter(raw["models"].values()))
    policy["api_model"] = "group/future-image-v99"
    raw["models"] = {"my-new-image": policy}
    raw["default_model"] = "my-new-image"
    endpoint = get_endpoint_config("another-service", protocol, config=example_config)
    model = endpoint.resolve_model(None, operation)
    refs = []
    if operation == "edit":
        path = tmp_path / "input.png"
        Image.new("RGB", (32, 32)).save(path)
        refs.append(path)
    request = ImageRequest(
        operation=operation, prompt="draw", model=model, references=refs
    )
    validate_request(request)
    adapter = {
        "openai": OpenAIAdapter,
        "gemini": GeminiAdapter,
        "seedream": SeedreamAdapter,
    }[protocol](endpoint)

    def respond(req):
        encoded = base64.b64encode(b"result").decode()
        if protocol == "gemini":
            assert req.url.path.endswith(
                "/models/group/future-image-v99:generateContent"
            )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"inlineData": {"data": encoded}}]}}
                    ]
                },
            )
        if protocol == "openai" and operation == "edit":
            assert b"group/future-image-v99" in req.content
            assert req.url.path.endswith("/images/edits")
        else:
            assert json.loads(req.content)["model"] == "group/future-image-v99"
            assert req.url.path.endswith("/images/generations")
        return httpx.Response(200, json={"data": [{"b64_json": encoded}]})

    monkeypatch.setattr(
        adapter, "_client", lambda: httpx.Client(transport=httpx.MockTransport(respond))
    )
    assert adapter.execute(request)[0].data == b"result"
