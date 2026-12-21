"""
"New Pet Alert" digest email: HTML (table layout, inline styles, so it holds
up in Gmail, Apple Mail and on phones) plus a plain-text version. Pure
rendering; everything user-supplied is escaped.
"""
from dataclasses import dataclass
from html import escape
from typing import Optional

# Breedly palette (matches the other transactional emails)
_CORAL = "#ff6b6b"
_TEAL = "#4ecdc4"
_INK = "#1f2937"
_MUTED = "#4b5563"
_FAINT = "#9ca3af"
_PAGE = "#f0f0f0"
_CARD_BG = "#fff7f5"
_FONT = "'Poppins', 'Helvetica Neue', Arial, sans-serif"


@dataclass(frozen=True)
class PetCard:
    name: str
    gender_age: str            # "Male, 8 weeks"
    place: Optional[str]       # "Austin, TX"
    cared_for_by: str          # kennel or breeder name
    details_url: str
    image_url: Optional[str]   # absolute, or None for the paw placeholder


@dataclass(frozen=True)
class AlertDigest:
    criteria: str              # "Dogs: Golden Retriever — within 60 miles of ZIP 21704"
    pets: list[PetCard]
    more_count: int            # matches not shown in this email
    search_url: str
    unsubscribe_url: str

    @property
    def subject(self) -> str:
        n = len(self.pets) + self.more_count
        return "New Pet Alert: a new pet matches your search" if n == 1 \
            else f"New Pet Alert: {n} new pets match your search"


def _button(url: str, label: str) -> str:
    url, label = escape(url, quote=True), escape(label)
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td align="center" bgcolor="{_CORAL}" style="border-radius:24px;">
<a href="{url}" target="_blank" style="display:inline-block;padding:11px 26px;font-family:{_FONT};font-size:14px;font-weight:600;color:#ffffff;text-decoration:none;border-radius:24px;">{label}</a>
</td></tr></table>"""


def _pet_row(pet: PetCard) -> str:
    if pet.image_url:
        photo = (f'<img src="{escape(pet.image_url, quote=True)}" width="200" alt="{escape(pet.name, quote=True)}" '
                 f'style="display:block;width:100%;max-width:200px;height:auto;border:0;border-radius:12px;">')
    else:
        photo = (f'<table role="presentation" width="200" cellpadding="0" cellspacing="0" border="0"><tr>'
                 f'<td height="160" align="center" valign="middle" bgcolor="{_CARD_BG}" '
                 f'style="border-radius:12px;font-size:48px;line-height:160px;">&#128062;</td></tr></table>')
    place = (f'<p style="margin:0 0 2px;font-size:14px;line-height:1.5;color:{_MUTED};">&#128205; {escape(pet.place)}</p>'
             if pet.place else "")
    return f"""<tr><td style="padding:0 0 28px;font-size:0;line-height:0;">
<!--[if mso]><table role="presentation" width="496" cellpadding="0" cellspacing="0" border="0"><tr><td width="200" valign="top"><![endif]-->
<div class="col" style="display:inline-block;width:100%;max-width:200px;vertical-align:top;font-size:14px;line-height:1.5;">
{photo}
</div>
<!--[if mso]></td><td width="296" valign="top"><![endif]-->
<div class="col" style="display:inline-block;width:100%;max-width:296px;vertical-align:top;font-size:14px;line-height:1.5;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td class="pet-text" style="padding:4px 0 0 20px;font-family:{_FONT};">
<p style="margin:0 0 8px;font-size:20px;font-weight:700;line-height:1.3;color:{_INK};">{escape(pet.name)}</p>
<p style="margin:0 0 2px;font-size:14px;line-height:1.5;color:{_MUTED};">&#128062; {escape(pet.gender_age)}</p>
{place}
<p style="margin:12px 0 2px;font-size:13px;line-height:1.5;color:{_FAINT};">Cared for by:</p>
<p style="margin:0 0 16px;font-size:14px;line-height:1.5;color:{_INK};font-weight:600;">{escape(pet.cared_for_by)}</p>
{_button(pet.details_url, "See details")}
</td></tr></table>
</div>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr>"""


def render_html(d: AlertDigest) -> str:
    search_url = escape(d.search_url, quote=True)
    unsubscribe_url = escape(d.unsubscribe_url, quote=True)
    more = ""
    if d.more_count:
        noun = "pet" if d.more_count == 1 else "pets"
        more = f"""<tr><td align="center" style="padding:0 0 28px;font-family:{_FONT};">
<p style="margin:0 0 14px;font-size:14px;color:{_MUTED};">…and {d.more_count} more {noun} matching your search.</p>
{_button(d.search_url, "See all matches")}
</td></tr>"""
    pets = "".join(_pet_row(p) for p in d.pets)
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting"><title>New Pet Alert</title>
<style>
@media only screen and (max-width:600px) {{
  .container {{ width:100% !important; }}
  .col {{ max-width:100% !important; }}
  .pet-text {{ padding:14px 0 0 0 !important; }}
}}
</style>
</head>
<body style="margin:0;padding:0;background:{_PAGE};">
<div style="display:none;max-height:0;overflow:hidden;">New pets match your saved Breedly search.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{_PAGE}"><tr>
<td align="center" style="padding:32px 12px;">
<table role="presentation" class="container" width="560" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff" style="width:560px;max-width:560px;background:#ffffff;border-radius:12px;">
<tr><td align="center" bgcolor="{_TEAL}" style="padding:22px 24px;border-radius:12px 12px 0 0;font-family:{_FONT};">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td width="40" height="40" align="center" valign="middle" bgcolor="{_CORAL}" style="border-radius:20px;color:#ffffff;font-size:22px;font-weight:700;font-family:{_FONT};">B</td>
<td style="padding-left:10px;font-size:22px;font-weight:700;color:#ffffff;font-family:{_FONT};">Breedly</td>
</tr></table>
</td></tr>
<tr><td style="padding:32px 32px 8px;font-family:{_FONT};">
<h1 style="margin:0 0 14px;font-size:30px;line-height:1.2;font-weight:700;color:{_INK};text-align:center;">New Pet Alert</h1>
<p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:{_MUTED};">Meet your latest matches, based on your saved alert:</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>
<td bgcolor="{_CARD_BG}" style="padding:18px 20px;border-radius:10px;border:1px solid #ffe1dc;font-family:{_FONT};">
<p style="margin:0 0 10px;font-size:16px;line-height:1.5;font-weight:600;color:{_INK};">{escape(d.criteria)}</p>
<p style="margin:0 0 10px;font-size:13px;line-height:1.5;color:{_MUTED};">Want to change your criteria? Cancel this alert and start a new one
<a href="{search_url}" target="_blank" style="color:{_INK};font-weight:700;">here</a>.</p>
<p style="margin:0;font-size:13px;"><a href="{unsubscribe_url}" target="_blank" style="color:#d64545;">Cancel this alert</a></p>
</td></tr></table>
</td></tr>
<tr><td style="padding:24px 32px 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
{pets}
{more}
</table>
</td></tr>
<tr><td style="padding:16px 32px 24px;border-top:1px solid #e5e7eb;text-align:center;font-family:{_FONT};">
<p style="margin:0 0 6px;font-size:12px;line-height:1.5;color:{_FAINT};">You get this email because you asked Breedly to tell you about new pets matching this search. We send at most one email a day per alert.</p>
<p style="margin:0;font-size:12px;color:{_FAINT};"><a href="{unsubscribe_url}" target="_blank" style="color:{_FAINT};">Cancel this alert</a> &middot; &copy; Breedly &mdash; Connecting breeders with loving families.</p>
</td></tr>
</table>
</td></tr></table>
</body></html>"""


def render_text(d: AlertDigest) -> str:
    lines = [
        "New Pet Alert",
        "",
        "Meet your latest matches, based on your saved alert:",
        d.criteria,
        "",
    ]
    for p in d.pets:
        lines += [p.name, p.gender_age]
        if p.place:
            lines.append(p.place)
        lines += [f"Cared for by: {p.cared_for_by}", f"See details: {p.details_url}", ""]
    if d.more_count:
        lines += [f"...and {d.more_count} more. See all matches: {d.search_url}", ""]
    lines += [
        f"Want to change your criteria? Cancel this alert and start a new one: {d.search_url}",
        f"Cancel this alert: {d.unsubscribe_url}",
    ]
    return "\n".join(lines)
