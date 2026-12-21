"""Rendering of the 'New Pet Alert' digest email."""
from app.services.search_alert_email import AlertDigest, PetCard, render_html, render_text


def _digest(**kw):
    pets = kw.pop("pets", [
        PetCard(name="Willie", gender_age="Male, 8 weeks", place="Baltimore, MD",
                cared_for_by="Sunny Paws Kennel", details_url="https://breedly.us/offspring/1",
                image_url="https://api.breedly.us/storage/w.jpg"),
        PetCard(name="Daisy", gender_age="Female, 9 weeks", place=None,
                cared_for_by="Jane", details_url="https://breedly.us/offspring/2", image_url=None),
    ])
    return AlertDigest(
        criteria="Dogs: Golden Retriever — within 60 miles of ZIP 21704",
        pets=pets, more_count=kw.pop("more_count", 0),
        search_url="https://breedly.us/search-pets?zip=21704&radius=60",
        unsubscribe_url="https://breedly.us/search-alerts/unsubscribe?token=abc.def",
    )


def test_html_has_the_reference_structure():
    html = render_html(_digest())
    assert "Breedly" in html
    assert "New Pet Alert" in html
    assert "Meet your latest matches, based on your saved alert:" in html
    assert "Dogs: Golden Retriever — within 60 miles of ZIP 21704" in html
    assert "Cancel this alert" in html
    assert "https://breedly.us/search-alerts/unsubscribe?token=abc.def" in html
    assert "Want to change your criteria?" in html
    for text in ("Willie", "Male, 8 weeks", "Baltimore, MD", "Cared for by:", "Sunny Paws Kennel", "See details",
                 "https://breedly.us/offspring/1", 'src="https://api.breedly.us/storage/w.jpg"'):
        assert text in html
    # second pet has no photo: paw placeholder instead of an <img>
    assert html.count("<img") == 1
    assert 'role="presentation"' in html and "max-width:600px" in html


def test_html_escapes_user_content():
    evil = PetCard(name="<script>x</script>", gender_age="Male, 1 week", place="<b>X</b>",
                   cared_for_by='"><img src=x onerror=1>', details_url='https://b/"onmouseover=1',
                   image_url=None)
    html = render_html(_digest(pets=[evil]))
    assert "<script>" not in html and "<b>X</b>" not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html
    assert '"onmouseover' not in html


def test_more_matches_and_subject():
    d = _digest(more_count=3)
    assert "3 more pets" in render_html(d)
    assert "See all matches" in render_html(d)
    assert d.subject == "New Pet Alert: 5 new pets match your search"
    single = _digest(pets=_digest().pets[:1])
    assert single.subject == "New Pet Alert: a new pet matches your search"


def test_text_version():
    text = render_text(_digest(more_count=1))
    assert "New Pet Alert" in text
    assert "Dogs: Golden Retriever — within 60 miles of ZIP 21704" in text
    assert "Willie\nMale, 8 weeks\nBaltimore, MD\nCared for by: Sunny Paws Kennel" in text
    assert "See details: https://breedly.us/offspring/1" in text
    assert "Cancel this alert: https://breedly.us/search-alerts/unsubscribe?token=abc.def" in text
    assert "...and 1 more" in text
