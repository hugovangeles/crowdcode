import pytest

from app.services.web_fetch import WebFetchError, fetch_page, html_to_text


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/health", "http://localhost/", "http://169.254.169.254/latest",
                                 "http://10.0.0.1/", "file:///etc/passwd", "ftp://example.com/"])
def test_fetch_url_refuses_non_public_targets(url):
    with pytest.raises(WebFetchError):
        fetch_page(url)


def test_html_to_text_keeps_structure_and_drops_scripts():
    out = html_to_text("<h1>Title</h1><script>alert(1)</script><p>Hello <a href='/x'>link</a></p><ul><li>one</li></ul>")
    assert "# Title" in out and "link [/x]" in out and "- one" in out and "alert" not in out
