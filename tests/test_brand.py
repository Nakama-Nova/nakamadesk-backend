"""One look everywhere: the logo and the letterhead's contacts on emails and web pages."""

from types import SimpleNamespace

from app.services import brand, letter_pdf_service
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


def test_a_letter_is_sealed_unless_it_is_void(monkeypatch):
    drawn = []
    monkeypatch.setattr(letter_pdf_service.Seal, "draw", lambda self: drawn.append(1))
    monkeypatch.setitem(
        letter_pdf_service.BODIES, "any", lambda letter, p: [letter_pdf_service.P("x")]
    )
    monkeypatch.setitem(letter_pdf_service.TITLES, "any", "ANY")
    letter = SimpleNamespace(
        kind="any",
        status="issued",
        number="L-1",
        subject="",
        void_reason="typed wrong",
        payload={"letterhead": {"name": "Vriksha Studios"}},
    )
    letter_pdf_service.render(letter)
    assert drawn == [1]
    letter.status = "void"
    letter_pdf_service.render(letter)
    assert drawn == [1]


def test_each_letter_gets_its_own_seal():
    job = letter_pdf_service._seal_for("offer_letter", "Vriksha Studios")
    assert job.middle == "PROPRIETOR"
    assert letter_pdf_service._seal_for("quotation", "Vriksha Studios").middle == ""
