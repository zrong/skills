import json
import subprocess
from pathlib import Path

from PIL import Image

from imggen.cli import main


def test_remove_background_uses_local_chroma_even_with_matting_path(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    project = tmp_path / "matting" / "scripts"
    project.mkdir(parents=True)
    (project / "pyproject.toml").touch()
    monkeypatch.setenv("MATTING_SKILL_DIR", str(project.parent))

    def unexpected_subprocess(*args, **kwargs):
        raise AssertionError("remove-background must run locally")

    monkeypatch.setattr(subprocess, "run", unexpected_subprocess)
    source = tmp_path / "source.png"
    output = tmp_path / "transparent.png"
    image = Image.new("RGB", (16, 16), (0, 255, 0))
    image.paste((255, 0, 0), (4, 4, 12, 12))
    image.save(source)
    original = source.read_bytes()

    assert main(["remove-background", "--input", str(source), "--out", str(output)]) == 0
    assert json.loads(capsys.readouterr().out)["backend"] == "chroma-key"
    assert source.read_bytes() == original
    with Image.open(output) as result:
        alpha = result.getchannel("A")
        assert alpha.getpixel((0, 0)) == 0
        assert alpha.getpixel((8, 8)) == 255


def test_remove_background_dry_run_and_no_fallback(tmp_path: Path, capsys) -> None:
    source = tmp_path / "source.png"
    output = tmp_path / "transparent.png"
    Image.new("RGB", (16, 16), (0, 255, 0)).save(source)
    args = ["remove-background", "--input", str(source), "--out", str(output)]

    assert main([*args, "--no-matting", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["backend"] == "chroma-key-dry-run"
    assert main([*args, "--no-fallback"]) != 0
    assert "--no-fallback" in capsys.readouterr().err
    assert not output.exists()
