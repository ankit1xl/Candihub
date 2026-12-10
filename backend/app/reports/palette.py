# featureos:scheduled-reports-module@1.0.10
"""The colours, faces and fixed words every report output draws with (parts 27, 85, 102).

Everything here is Candihub's light theme (frontend/src/index.css ``:root``), written out because e-mail clients,
PDF engines and spreadsheets read no CSS variables. Outputs are light-locked: a report looks the same for every
reader whatever their theme (parts 112, page "one theme").

* ``PALETTE`` — the fourteen e-mail tokens of the fixed template, by the spec's names (never renamed, part 102):

  ======== =========== =========================================================
  token     value      Candihub source
  ======== =========== =========================================================
  ground    #f1f1f2    --background (the shell behind the panel)
  card      #ffffff    --panel / --card
  band      #0b2a27    the wordmark ink of Candihub's own e-mail (mailer.layout)
  brand     #0c8276    --acc-light (Candihub teal, the primary action)
  brandOnDark #2fc4b2  --acc-dark (the accent as drawn on a dark ground)
  soft      #e7f3f1    --acc-soft (teal 10 % on white)
  ok        #18884a    --success
  warn      #a8620a    --warning
  grey      #d9d9dd    --chart-bar
  alert     #c9302c    --destructive
  ink       #0c0c0e    --foreground
  mut       #56565e    --muted-foreground
  sub       #6b6b73    --faint, darkened to reach 4.5:1 on white
  line      #e6e6e8    --border flattened on white
  ======== =========== =========================================================

* ``BOARD`` — the Summary sheet's palette (spec "The grid"), the spec's roles mapped onto the same tokens: its navy is
  Candihub's band ink, its gold (Track B) is Candihub teal, the reds, ambers and greens are Candihub's status colours.
"""

from __future__ import annotations

from pathlib import Path

from app.reports.model import PRODUCT

PALETTE: dict[str, str] = {
    "ground": "#f1f1f2", "card": "#ffffff", "band": "#0b2a27", "brand": "#0c8276", "brandOnDark": "#2fc4b2",
    "soft": "#e7f3f1", "ok": "#18884a", "warn": "#a8620a", "grey": "#d9d9dd", "alert": "#c9302c",
    "ink": "#0c0c0e", "mut": "#56565e", "sub": "#6b6b73", "line": "#e6e6e8",
}

# The interface stack, used for both slots: Candihub has one face (Google Sans) and no web font is loaded in a mail.
SANS = "'Google Sans', 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
DISPLAY = SANS

TAGLINE = "CVs read once, scored against every open job"
WORDMARK = (PRODUCT[:-2], PRODUCT[-2:])          # "Candi" white, "hub" in brandOnDark

# ---------------------------------------------------------------- the Summary board and the workbook
BOARD: dict[str, str] = {
    "navy": "#0b2a27",            # titles, header fills, Track A bars, figures on slate tiles, the tab
    "ink": "#0c0c0e", "ink2": "#56565e", "sub": "#6b6b73",
    "red": "#c9302c", "red_fill": "#fcefee", "red_text": "#a8231f",
    "amber": "#a8620a", "amber_fill": "#fbf3e6", "amber_text": "#7a4706",
    "green": "#18884a", "green_fill": "#edf7f1", "green_text": "#0f5c31",
    "gold": "#0c8276", "gold_light": "#8fcac2",          # Track B bars; the funnel's last step
    "bluegrey": "#a3a3ab", "light": "#d9d9dd", "pale": "#ececee",
    "card": "#f4f4f5", "card_line": "#e6e6e8", "track": "#f4f4f5", "band_row": "#f4f4f5",
    "empty_block": "#e6e6e8",
    "slate": "#a3a3ab",
    "white": "#ffffff",
}
FUNNEL_STEPS: tuple[str, ...] = ("#0b2a27", "#1d4a45", "#2f6a63", "#4f8a82", "#8fcac2")

# A tone (model.Tone) as drawn on the board: (accent bar / figure colour, fill, text on the fill).
TONE: dict[str, tuple[str, str, str]] = {
    "ok": (BOARD["green"], BOARD["green_fill"], BOARD["green_text"]),
    "warn": (BOARD["amber"], BOARD["amber_fill"], BOARD["amber_text"]),
    "alert": (BOARD["red"], BOARD["red_fill"], BOARD["red_text"]),
    "grey": (BOARD["bluegrey"], BOARD["pale"], BOARD["ink2"]),
    "brand": (BOARD["gold"], PALETTE["soft"], BOARD["navy"]),
    "slate": (BOARD["slate"], BOARD["card"], BOARD["navy"]),
}

# The oversight verdicts (part 82): fill and text; "Not counted" stays plain.
VERDICT: dict[str, tuple[str | None, str]] = {
    "Needs attention": (BOARD["red_fill"], BOARD["red_text"]),
    "Watch": (BOARD["amber_fill"], BOARD["amber_text"]),
    "On track": (BOARD["green_fill"], BOARD["green_text"]),
    "Not counted": (None, BOARD["ink"]),
}

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
FONT_REGULAR = FONTS_DIR / "LiberationSans-Regular.ttf"
FONT_BOLD = FONTS_DIR / "LiberationSans-Bold.ttf"


def tone_colour(tone: str | None) -> str:
    return TONE.get(tone or "slate", TONE["slate"])[0]
