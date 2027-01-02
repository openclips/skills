"""Colours as a person names them on the page of the preview: plain English words, and a few calm ones to press.

A word stands for one colour of a list. Two of them are a mixture, in which a thing (`clay`) counts more than the name of a
hue (`red`), and `light` or `dark` moves it to white or black. A word that is not in the list is no colour, so nothing is guessed."""
from __future__ import annotations

import re

HUES = {name: code for name, code in re.findall(r"(\w+) (#\w{6})", """
    black #141414 white #ffffff grey #82878d gray #82878d red #c23a2e orange #d9722b yellow #e0b02e green #3f7d4f blue #2f62a8
    purple #6c4a93 violet #6c4a93 pink #dc7f9d brown #76512f turquoise #2a9d96""")}
THINGS = {name: code for name, code in re.findall(r"(\w+) (#\w{6})", """
    clay #b0583e terracotta #bd5f3e brick #9b3f30 rust #a5502b tomato #d2452f coral #e8755a salmon #ec9080 peach #f2b593 apricot #eda86a
    amber #d98e1f gold #c2963a mustard #c79a2b ochre #b07c26 honey #d9a441 lemon #efd84a sand #d9c5a0 beige #dccfb8 cream #f4ead6
    ivory #f8f4ea linen #efe6d8 stone #b4aca0 taupe #8a7c6e caramel #b67a3f chestnut #7b3f2a chocolate #4d3325 coffee #5b4232 espresso #35261e
    olive #6a6f36 moss #5f6f3c sage #93a58a forest #2c5a40 pine #274d41 emerald #1f7f5c mint #a5d8bf lime #9dbf3b teal #1d6f72
    petrol #1b5666 aqua #58b9bf sea #2f7f86 sky #7db4dd denim #3a5f86 navy #1b2a4a midnight #151d33 royal #2f4fb0 indigo #3d4386
    lavender #b3a5d6 lilac #b99fce plum #6a3558 aubergine #43263f berry #93294f raspberry #b5305a cherry #b0243a wine #6b2335
    burgundy #6b2335 maroon #6e2630 rose #d98c98 blush #f3dcd6 charcoal #2a2e33 graphite #3c4046 slate #55616e silver #c3c7cc""")}
SHADES = {"light": ("#ffffff", .4), "pale": ("#ffffff", .65), "pastel": ("#ffffff", .55), "soft": ("#ffffff", .25), "dark": ("#000000", .35), "deep": ("#000000", .25)}
_BESIDE = {"a", "an", "the", "our", "my", "very", "and", "of", "colour", "color"}

# What a person can press for each colour of a Board, the best ones first. For a dark ground the light ones at the end take their place.
CALM = {"accent": ("clay red", "ochre", "olive", "forest green", "teal", "denim blue", "indigo", "plum", "berry", "graphite", "amber", "coral", "mint", "sky blue", "lilac", "sand"),
        "ink": ("charcoal", "navy", "dark pine", "espresso", "aubergine", "dark wine", "dark petrol", "black", "cream", "white", "blush", "pale sky", "pale mint", "silver"),
        "paper": ("ivory", "linen", "pale sage", "pale sky", "blush", "pale lavender", "light silver", "white", "charcoal", "navy", "dark pine", "espresso", "aubergine", "dark wine")}


def _mixed(parts: list[tuple[str, float]]) -> str:
    whole = sum(much for _, much in parts)
    return "#" + "".join(f"{round(sum(int(code[i:i + 2], 16) * much for code, much in parts) / whole):02x}" for i in (1, 3, 5))


def code(said: str) -> str | None:
    """The colour that somebody wrote, as `#rrggbb`: a code, or words that all stand for one. None for anything else."""
    said = said.strip().lower()
    if (written := re.fullmatch(r"#?([0-9a-f]{6})", said)):
        return f"#{written[1]}"
    words = [word for word in re.split(r"[\s,-]+", re.sub(r"\boff[\s-]?white\b", "ivory", said)) if word and word not in _BESIDE]
    named = [(HUES[word], 1.0) if word in HUES else (THINGS[word], 2.5) for word in words if word in HUES or word in THINGS]
    shades = [SHADES[word] for word in words if word in SHADES]
    if not 1 <= len(named) <= 2 or len(named) + len(shades) != len(words):
        return None
    found = _mixed(named)
    for ground, much in shades:
        found = _mixed([(found, 1 - much), (ground, much)])
    return found
