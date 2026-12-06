from base64 import b64decode
from hashlib import sha256

import pytest

from app.services.image_preprocessing_service import ImagePreprocessingService
from app.services.image_validation_service import ImageValidationService


# Encoded fixtures and tensor hashes from the R3-01 reference application image.
# The JPEG contains a rotation EXIF tag. The WebP fixture uses lossy encoding.
@pytest.mark.parametrize(
    ("image_format", "mode", "tensor_hash", "encoded"),
    [
        pytest.param(
            "JPEG",
            "RGB",
            "04557cd66f0dcd4562d71f164e45c3eee3fa568aee3db4ab0c518260b7e31091",
            (
                "/9j/4AAQSkZJRgABAQAAAQABAAD/4QAiRXhpZgAATU0AKgAAAAgAAQESAAMAAAABAAYAAAAA"
                "AAD/2wBDAAcFBQYFBAcGBgYIBwcICxILCwoKCxYPEA0SGhYbGhkWGRgcICgiHB4mHhgZIzAk"
                "JiorLS4tGyIyNTEsNSgsLSz/2wBDAQcICAsJCxULCxUsHRkdLCwsLCwsLCwsLCwsLCwsLCws"
                "LCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCwsLCz/wAARCAAHAAkDASIAAhEBAxEB/8QA"
                "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQID"
                "AAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6"
                "Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWm"
                "p6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QA"
                "HwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
                "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5"
                "OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOk"
                "paanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oA"
                "DAMBAAIRAxEAPwCpZp4f8J2k8NjYNfahE3kp0jjWTcQwJIJyACeAQcAZ54g/tHxf/wA89O/O"
                "X/45RRXr4XBU501Vnq5en3aL/g92TjoKlKFNXa5YvVvdq76n/9k="
            ),
            id="jpeg-rgb",
        ),
        pytest.param(
            "PNG",
            "L",
            "e3bf247b98ca23c233b73709d9bc6bb61a0803e8203f0d971b28d2e187fba5df",
            (
                "iVBORw0KGgoAAAANSUhEUgAAAAkAAAAHCAAAAAD/8Di8AAAAIElEQVR4nGNkkIcCJmEokICx"
                "JIThYjCWhDCGmISwsDAAu0AFHKbGVOQAAAAASUVORK5CYII="
            ),
            id="png-l",
        ),
        pytest.param(
            "PNG",
            "RGBA",
            "fbb8c5f4c5901c25e6ed47087cda235b0dd745efce339331747a67875faa93d7",
            (
                "iVBORw0KGgoAAAANSUhEUgAAAAkAAAAHCAYAAADam2dgAAAAUElEQVR4nGNkYGBgkBfkZceH"
                "WYQ1rcWFBXnZcWEJQookCJvEB6FFUBTxoZoiYs0uL8jLLqzJy84irGkDVWTNLiyCZJImgg0x"
                "SQRVAuYWmCIAbksQ+Rcc3uwAAAAASUVORK5CYII="
            ),
            id="png-rgba",
        ),
        pytest.param(
            "WEBP",
            "RGBA",
            "16b89a314429815101b6320d0429dba3d0fc6abc0f91a656a3672de46c3bd3b9",
            (
                "UklGRsgAAABXRUJQVlA4WAoAAAAQAAAACAAABgAAQUxQSBcAAAABuYzof4BI22ZsEuZf7NEN"
                "REzABFAzJwBWUDggigAAAHACAJ0BKgkABwABQCYlsAJ0ugB3twOWdJZhJAAA/u+pfE281PbI"
                "xO+ZRpgSE3P1gDgS/sZloP/tly+z+N4i2Z4C3+kWcFcJVJGPfuRKTP6ibP20EjewOKoAMx75"
                "cfK/zjiuH+N/cmylQ0gbPvy8k2pP63vf39NGNdP84IMruNY2KtTB+f/9TaTAAA=="
            ),
            id="webp-rgba",
        ),
    ],
)
def test_release_fixture_preserves_preprocessing(
    image_format: str,
    mode: str,
    tensor_hash: str,
    encoded: str,
) -> None:
    contents = b64decode(encoded, validate=True)
    validated = ImageValidationService().validate(
        contents, f"image/{image_format.lower()}"
    )
    result = ImagePreprocessingService().preprocess_bytes(contents)

    assert (validated.format, validated.width, validated.height) == (
        image_format,
        9,
        7,
    )
    assert (result.original_format, result.original_mode) == (image_format, mode)
    assert (result.original_width, result.original_height) == (9, 7)
    assert result.array.shape == (3, 224, 224)
    assert sha256(result.array.tobytes()).hexdigest() == tensor_hash
