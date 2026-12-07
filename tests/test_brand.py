"""One look everywhere: the logo and the letterhead's contacts on emails and web pages."""

from app.services import brand
from app.services.letter_service import DEFAULT_PROFILE


def test_emails_carry_the_logo_and_the_letterhead_safely():
    head = {**DEFAULT_PROFILE, "address": "1 Temple <b> Road,\nSample Town"}
    page = brand.html_email(brand.paragraphs("Hi <script>"), head, "cid:logo")
    assert 'src="cid:logo"' in page
    assert "1 Temple &lt;b&gt; Road, Sample Town" in page
    assert "&lt;script&gt;" in page and "<script>" not in page
    text = brand.text_email("Hello", head)
    assert head["phone"] in text and brand.WEBSITE in text


def test_the_logo_is_public(client):
    r = client.get("/public/logo.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
