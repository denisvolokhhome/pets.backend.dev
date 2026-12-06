import pytest

from app.models.user import User
from app.services import mobile_signin_rules as rules


@pytest.mark.parametrize("target,expected", [
    ("/breeding/5?tab=x", "/breeding/5?tab=x"),
    ("/messages", "/messages"),
    ("https://evil.example/x", "/dashboard"),
    ("//evil.example", "/dashboard"),
    ("/\\evil.example", "/dashboard"),
    ("/login", "/dashboard"),
    ("/login?returnUrl=/x", "/dashboard"),
    ("/m", "/dashboard"),
    ("/messages\r\nX: y", "/dashboard"),
    ("/" + "a" * 600, "/dashboard"),
    ("", "/dashboard"),
    (None, "/dashboard"),
])
def test_safe_target(target, expected):
    assert rules.safe_target(target) == expected


def test_signin_url_puts_the_code_in_the_fragment():
    assert rules.signin_url("https://breedly.us/", "abc") == "https://breedly.us/m#abc"


def test_code_hash_is_stable_and_not_the_code():
    assert rules.code_hash("abc") == rules.code_hash("abc") != "abc"
    assert len(rules.code_hash("abc")) == 64 and rules.code_hash(None) == rules.code_hash("")


@pytest.mark.parametrize("email,masked", [
    ("lena@example.com", "l•••@example.com"),
    ("x@y.io", "x•••@y.io"),
    ("", ""),
    (None, ""),
    ("not-an-email", ""),
])
def test_mask_email(email, masked):
    assert rules.mask_email(email) == masked


def test_display_name_prefers_breedery_for_breeders():
    assert rules.display_name(User(is_breeder=True, breedery_name="Lena's Goldens", name="Lena")) == "Lena's Goldens"
    assert rules.display_name(User(is_breeder=False, breedery_name=None, name="Ann")) == "Ann"
    assert rules.display_name(User(is_breeder=False, breedery_name=None, name=None)) == "your Breedly account"
