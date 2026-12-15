from __future__ import annotations

import pytest

from app.services.safety import UnsafeUrl, ensure_public_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/api",
        "http://localhost:3000",
        "http://[::1]/",
        "http://10.0.0.5/",
        "http://192.168.1.10/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://0.0.0.0/",
        "",
    ],
)
def test_non_public_urls_are_rejected(url: str) -> None:
    with pytest.raises(UnsafeUrl):
        ensure_public_url(url)


def test_public_ip_literals_are_allowed() -> None:
    assert ensure_public_url("https://93.184.216.34/about") == "https://93.184.216.34/about"
    assert ensure_public_url("https://8.8.8.8/") == "https://8.8.8.8/"
