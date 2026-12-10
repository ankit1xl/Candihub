"""Company profile values: each one checked and normalised, and a logo accepted only as a safe image."""

import base64

import pytest

from app.services import company_profile as P

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g"/></defs>' \
      b'<rect width="10" height="10" fill="url(#g)"/><use href="#g"/></svg>'


def data_url(data: bytes, kind: str = "image/png") -> str:
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def test_regions_map_to_their_currency():
    assert P.region("ae") == ("AE", "AED") and P.region(" gb ") == ("GB", "GBP") and P.region("DE") == ("DE", "EUR")
    for bad in (None, "", "XX", "UAE", "A"):
        with pytest.raises(P.ProfileError):
            P.region(bad)
    out = P.regions_out()
    assert out[0] == {"code": "AE", "country": "United Arab Emirates", "currency": "AED"}
    assert len({r["code"] for r in out}) == len(out) and P.DEFAULT_REGION in P.REGIONS


def test_websites_are_normalised_and_unsafe_ones_refused():
    assert P.website("acmerealty.com") == "https://acmerealty.com"
    assert P.website(" HTTPS://WWW.Acme.co.uk/careers?x=1 ") == "https://www.acme.co.uk/careers?x=1"
    assert P.website("http://acme.ae:8080") == "http://acme.ae:8080"
    assert P.website("https://acme.com\n") == "https://acme.com"   # surrounding whitespace is trimmed
    assert P.website("") is None and P.website(None) is None and P.website("   ") is None
    for bad in ("javascript:alert(1)", "ftp://acme.com", "https://user:pw@acme.com", "https://localhost",
                "https://acme", "acme .com", "https://10.0.0.1", "https://acme.com:99999", "data:text/html,x",
                "https://" + "a" * 300 + ".com", "https://acme.com/a b", "https://acme.com/\x00"):
        with pytest.raises(P.ProfileError):
            P.website(bad)


def test_contact_details():
    assert P.email(" Support@AcmeRealty.com ") == "support@acmerealty.com"
    for bad in ("support", "a@b", "a b@c.com", "<x>@acme.com", "a@-acme.com", "a@acme..com"):
        with pytest.raises(P.ProfileError):
            P.email(bad)
    assert P.phone(" +971  4 555 0100 ") == "+971 4 555 0100" and P.phone("(04) 555-0100") == "(04) 555-0100"
    for bad in ("call me", "123", "+1 234 567 890 123 456", "+971<script>", "++971 4 555"):
        with pytest.raises(P.ProfileError):
            P.phone(bad)
    assert P.vat(" 100123456700003 ") == "100123456700003" and P.vat("gb 123-456/7") == "GB 123-456/7"
    for bad in ("-123", "12<3", "x" * 41):
        with pytest.raises(P.ProfileError):
            P.vat(bad)


def test_colours_and_text():
    assert P.color("#1A3330") == "#1a3330" and P.color("1a3330") == "#1a3330" and P.color("#abc") == "#aabbcc"
    assert P.color("") is None
    for bad in ("#12345", "red", "#gggggg", "rgb(0,0,0)"):
        with pytest.raises(P.ProfileError):
            P.color(bad)
    out = P.clean_profile({"legal_name": "  Acme   Realty LLC ", "tagline": "", "office_address": None})
    assert out == {"legal_name": "Acme Realty LLC", "tagline": None, "office_address": None}
    for name, bad in (("legal_name", "x" * 201), ("tagline", "x" * 161), ("office_address", "Dubai\x00"),
                      ("tagline", "a‮b")):
        with pytest.raises(P.ProfileError):
            P.clean_profile({name: bad})


def test_logos_are_recognised_by_their_bytes():
    assert P.parse_logo(data_url(PNG)) == (PNG, "image/png")
    assert P.parse_logo(data_url(JPG, "image/png")) == (JPG, "image/jpeg")   # the bytes decide, not the label
    assert P.parse_logo(data_url(WEBP, "image/webp"))[1] == "image/webp"
    assert P.parse_logo(data_url(b'<?xml version="1.0"?>\n' + SVG, "image/svg+xml"))[1] == "image/svg+xml"
    for bad in ("not a data url", "data:image/png;base64,@@@", data_url(b""), data_url(b"GIF89a" + b"\x00" * 10),
                data_url(b"%PDF-1.7"), data_url(b"<html><script>x</script></html>", "image/svg+xml"),
                data_url(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30)):
        with pytest.raises(P.ProfileError):
            P.parse_logo(bad)
    with pytest.raises(P.ProfileError, match="2 MB"):
        P.parse_logo(data_url(PNG + b"\x00" * P.LOGO_MAX_BYTES))


@pytest.mark.parametrize("svg", [
    b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><rect/></a></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><a href=" java&#x0A;script:alert(1)"><rect/></a></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink"><image x:href="https://evil.example/t.png"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">x</div></foreignObject></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(https://evil.example/x.css);</style></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:url(https://evil.example/x)"/></svg>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><set attributeName="href" to="javascript:alert(1)"/></svg>',
    b'<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
    b'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><svg/></html>',
    b'<svg xmlns="http://www.w3.org/2000/svg"><rect',
])
def test_unsafe_or_broken_svgs_are_refused(svg):
    with pytest.raises(P.ProfileError):
        P.parse_logo(data_url(svg, "image/svg+xml"))


def test_logo_url_changes_with_each_logo():
    from datetime import datetime, timezone

    from app.models import Company

    c = Company(id=7, name="Acme", slug="acme", region="AE", currency="AED")
    assert P.logo_url(c) is None
    P.set_logo(c, data_url(PNG))
    first = P.logo_url(c)
    assert first and first.startswith("/api/companies/7/logo?v=") and c.logo == PNG
    c.logo_updated_at = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert P.logo_url(c) != first
    P.set_logo(c, None)
    assert (c.logo, c.logo_type, c.logo_updated_at, P.logo_url(c)) == (None, None, None, None)
    assert P.profile_out(c)["country"] == "United Arab Emirates"
