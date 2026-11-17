from copy import deepcopy
from pathlib import Path

import pytest
import tomlkit

from imggen.config import get_endpoint_config, list_providers
from imggen.migration import migrate_config
from imggen.models import ConfigError
from imggen.profiles import load_profiles


def minimal(model="gpt-image-2.6-all", **kwargs):
    return {"image-generation": {"providers": {"local": {
        "base_url": "https://example.invalid/v1", "api_key": "test-only",
        "default_model": model, **kwargs,
    }}}}


def test_minimal_exact_match_and_listing():
    cfg = minimal()
    endpoint = get_endpoint_config(config=cfg)
    assert endpoint.adapter == "openai"
    assert endpoint.resolve_model(None, "generate").api_model == "gpt-image-2.6-all"
    assert list_providers(config=cfg)[0]["endpoints"][0]["adapter"] == "openai"


def test_alias_binding_preserves_sent_id_and_auth_override():
    cfg = minimal("group/private", profile="apiyi-nano-banana-2.1", auth="x-goog-api-key")
    endpoint = get_endpoint_config(config=cfg)
    assert endpoint.adapter == "gemini"
    assert endpoint.auth == "x-goog-api-key"
    assert endpoint.resolve_model(None, "edit").api_model == "group/private"


@pytest.mark.parametrize("cfg", [
    minimal("unknown"),
    minimal("group/gpt-image"),
    minimal(profile="missing"),
    minimal(profile=["bad"]),
    minimal(profile=""),
    minimal(profile=[]),
])
def test_unknown_or_ambiguous_requires_explicit_valid_profile(cfg):
    with pytest.raises(ConfigError, match="profile"):
        get_endpoint_config(config=cfg)


def test_extra_models_and_protocol_mismatch():
    cfg = minimal(models={"other": {"profile": "apiyi-gpt-image-2.6-all"}})
    endpoint = get_endpoint_config(config=cfg)
    assert endpoint.resolve_model("other", "edit").api_model == "other"
    cfg["image-generation"]["providers"]["local"]["models"]["other"]["profile"] = "apiyi-nano-banana-2.1"
    with pytest.raises(ConfigError, match="拆分 endpoints"):
        get_endpoint_config(config=cfg)


def test_default_binding_conflict_is_not_silently_overridden():
    cfg = minimal(profile="apiyi-gpt-image-2.6-all", models={
        "gpt-image-2.6-all": {"profile": "hc88-gpt-image-group"}
    })
    with pytest.raises(ConfigError, match="冲突"):
        get_endpoint_config(config=cfg)


def test_ambiguous_exact_alias_requires_profile(monkeypatch):
    from imggen import profiles

    registry = profiles.load_profiles()
    registry["duplicate"] = deepcopy(registry["apiyi-gpt-image-2.6-all"])
    monkeypatch.setattr(profiles, "load_profiles", lambda: registry)
    with pytest.raises(ConfigError, match="唯一"):
        get_endpoint_config(config=minimal())


def test_endpoint_cannot_override_profile_capabilities():
    with pytest.raises(ConfigError, match="迁移"):
        get_endpoint_config(config=minimal(capabilities=["anything"]))


def test_legacy_policy_is_rejected_even_by_list():
    cfg = minimal(models={"gpt-image-2.6-all": {"capabilities": ["quality"]}})
    for load in [get_endpoint_config, list_providers]:
        with pytest.raises(ConfigError, match="迁移"):
            load(config=cfg)


def legacy_config():
    cfg = minimal("group/gpt-image")
    raw = cfg["image-generation"]["providers"]["local"]
    raw["adapter"] = "openai"
    raw["models"] = {"group/gpt-image": deepcopy(load_profiles()["hc88-gpt-image-group"]["policy"])}
    cfg["unrelated"] = {"api_key": "other-test-secret", "enabled": True}
    return cfg


def test_migration_dry_run_idempotence_secrets_and_unrelated_sections(tmp_path: Path):
    path = tmp_path / "config.toml"
    cfg = legacy_config()
    path.write_text(tomlkit.dumps(cfg))
    path.chmod(0o600)
    before = path.read_bytes()
    assert migrate_config(path, dry_run=True)
    assert path.read_bytes() == before
    assert migrate_config(path)
    parsed = tomlkit.parse(path.read_text())
    assert parsed["unrelated"] == cfg["unrelated"]
    assert parsed["image-generation"]["providers"]["local"]["api_key"] == "test-only"
    assert path.stat().st_mode & 0o777 == 0o600
    endpoint = get_endpoint_config(config=parsed)
    assert endpoint.resolve_model(None, "edit").api_model == "group/gpt-image"
    assert parsed["image-generation"]["providers"]["local"]["profile"] == "hc88-gpt-image-group"
    after = path.read_bytes()
    assert not migrate_config(path)
    assert path.read_bytes() == after


def test_unmatched_migration_leaves_whole_file_unchanged(tmp_path: Path):
    cfg = legacy_config()
    raw = cfg["image-generation"]["providers"]["local"]
    raw["models"]["custom"] = deepcopy(raw["models"]["group/gpt-image"])
    raw["models"]["custom"]["max_references"] = 999
    path = tmp_path / "config.toml"
    path.write_text(tomlkit.dumps(cfg))
    before = path.read_bytes()
    with pytest.raises(ConfigError, match="无法匹配"):
        migrate_config(path)
    assert path.read_bytes() == before


def test_every_packaged_profile_can_construct_policy():
    for name in load_profiles():
        endpoint = get_endpoint_config(config=minimal("group/test", profile=name))
        assert endpoint.models
