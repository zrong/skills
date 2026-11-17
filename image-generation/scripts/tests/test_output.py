from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest

from imggen.models import ImageArtifact, ImggenError
from imggen.output import output_paths, preflight_outputs, save_artifacts


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (3, 2), "red").save(buffer, format="JPEG")
    return buffer.getvalue()


def test_explicit_extension_transcodes_artifact(tmp_path: Path) -> None:
    output = tmp_path / "result.png"
    saved = save_artifacts(
        [ImageArtifact(_jpeg(), "image/jpeg")], str(output), None, None, False
    )
    with Image.open(saved[0]) as image:
        assert image.format == "PNG"
        assert image.size == (3, 2)


def test_suffixless_output_gets_extension(tmp_path: Path) -> None:
    assert output_paths(1, str(tmp_path / "result"), None, None)[0].suffix == ".png"


def test_transparent_jpeg_path_rejected_before_generation(tmp_path: Path) -> None:
    with pytest.raises(ImggenError, match="alpha"):
        preflight_outputs(
            1, str(tmp_path / "result.jpg"), None, None, False, background="transparent"
        )


def test_transparent_save_checks_actual_alpha_and_preserves_it(tmp_path: Path) -> None:
    raw = BytesIO()
    image = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    image.putpixel((1, 1), (255, 0, 0, 255))
    image.save(raw, format="PNG")
    paths = save_artifacts(
        [ImageArtifact(raw.getvalue())],
        str(tmp_path / "alpha.png"),
        None,
        None,
        False,
        2,
        background="transparent",
    )
    for path in paths:
        with Image.open(path) as saved:
            assert saved.getchannel("A").getextrema()[0] < 255
            assert saved.getchannel("A").getextrema()[1] > 0


def test_opaque_result_does_not_satisfy_transparent_request(tmp_path: Path) -> None:
    out = tmp_path / "fake-alpha.png"
    with pytest.raises(ImggenError, match="没有有效"):
        save_artifacts(
            [ImageArtifact(_jpeg(), "image/jpeg")],
            str(out),
            None,
            None,
            False,
            background="transparent",
        )
    assert not out.exists()
