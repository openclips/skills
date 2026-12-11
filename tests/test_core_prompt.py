"""One function builds every prompt from three parts, and each part has one home: what is in
the picture, how it looks (the parts of the style, unchanged) and what the model needs (its
registry record)."""
from __future__ import annotations

import pytest

from core import prompt

FELT = "## Drawn\nEverything is cut from felt,  with visible stitches.\n\n## Colours\nSix flat colours — no black.\n\n## Finish\nSoft light from the left.\n"
GAME = "## Drawn\nReal-time 3D render. Hand-painted textures.\n\n## Colours\nTeal shadows, orange highlights.\n\n## Finish\nLow evening light with a strong rim.\n"
SHOWS = "A reference sheet of one object: the red mug, enamel mug, with a chipped rim."
NEEDS = {"names": {"picture": "Image {n}"}, "always": ["The picture carries no writing."]}


def test_a_prompt_has_three_parts_in_one_order():
    built = prompt.build(shows=SHOWS, style=FELT, needs=NEEDS, pictures=[{"shows": "is the mug"}])

    assert built == ("Image 1 is the mug.\n\n"
                     "A reference sheet of one object: the red mug, enamel mug, with a chipped rim.\n\n"
                     "Everything is cut from felt,  with visible stitches.\nSix flat colours — no black.\nSoft light from the left.\n\n"
                     "The picture carries no writing.")


def test_the_parts_of_the_style_stand_in_the_prompt_byte_for_byte():
    built = prompt.build(shows=SHOWS, style=FELT, needs={})

    for part in ("Everything is cut from felt,  with visible stitches.", "Six flat colours — no black.", "Soft light from the left."):
        assert part in built
    assert "##" not in built and "Drawn" not in built, "a heading names a part and is no part of the look"


def test_two_styles_change_the_look_and_nothing_else():
    def without_look(style: str) -> str:
        built = prompt.build(shows=SHOWS, style=style, needs=NEEDS, pictures=[{"shows": "is the mug"}])
        for part in prompt.parts(style).values():
            assert part in built
            built = built.replace(part, "")
        return built
    assert without_look(FELT) == without_look(GAME)


def test_a_bound_picture_is_named_as_the_record_of_the_model_says():
    two = [{"shows": "is Mara"}, {"shows": "is the shop"}]

    assert prompt.build(shows="x", style=FELT, needs={"names": {"picture": "Image {n}"}}, pictures=two).startswith(
        "Image 1 is Mara. Image 2 is the shop.\n\n")
    assert prompt.build(shows="x", style=FELT, needs={"names": {"picture": "<IMAGE_REF_{i}>"}}, pictures=two).startswith(
        "<IMAGE_REF_0> is Mara. <IMAGE_REF_1> is the shop.\n\n")
    assert prompt.build(shows="x", style=FELT, needs={"names": {"picture": "the {nth} reference picture"}}, pictures=two).startswith(
        "The first reference picture is Mara. The second reference picture is the shop.\n\n")


def test_a_picture_bound_to_a_model_whose_record_names_none_is_a_fault():
    with pytest.raises(ValueError, match="names no picture"):
        prompt.build(shows="x", style=FELT, needs={}, pictures=[{"shows": "is Mara"}])


def test_what_to_avoid_stands_only_where_the_record_names_a_place_for_it():
    style = FELT + "\n## Avoid\nGradients and lens blur.\n"

    assert "Gradients" not in prompt.build(shows="x", style=style, needs={})
    assert prompt.build(shows="x", style=style, needs={"avoid": "Leave out: {avoid}"}).endswith("\n\nLeave out: Gradients and lens blur.")
    assert "Leave out" not in prompt.build(shows="x", style=FELT, needs={"avoid": "Leave out: {avoid}"})


def test_a_style_with_one_part_gives_that_part_alone():
    assert prompt.build(shows="x", style="## Drawn\nCut from felt.\n", needs={}) == "x\n\nCut from felt."


def test_the_line_of_an_asset_is_one_fixed_sentence_from_its_words():
    asset = {"id": "mug", "name": "The red mug", "what": "enamel mug", "signature": "a chipped rim and a black handle", "takes": []}

    assert prompt.line(asset) == "The red mug, enamel mug, with a chipped rim and a black handle."
    assert prompt.sheet("One sheet of one object: {line}\n\nFive cells.", asset) == \
        "One sheet of one object: The red mug, enamel mug, with a chipped rim and a black handle.\n\nFive cells."


PHOTO_CINEMA = (
    "## Drawn\nCinematic photography on a steady 35mm lens framing the terrace.\n\n"
    "## Colours\nDeep indigo dusk against warm 2700K amber lamplight.\n\n"
    "## Finish\nMotivated golden-hour raking sun and practical warm lamps with gentle highlight roll-off.\n"
)


DUSK = (
    "## Drawn\nWide photographic frames at eye level along stone quays. Places read as calm harbours after dark.\n\n"
    "## Colours\nWarm-cool balance: deep dusk blue skies meet amber lamplight, ivory stone, sand, and brass; greens stay restrained.\n\n"
    "## Finish\nCinema prime optics with gentle highlight roll-off. Low golden-hour raking sun or blue-hour twilight sky "
    "answered by warm lamps, while windows hold detail. Honed stone and timber grain render crisply.\n\n"
    "## Avoid\nBaked-in text, logos, or night-vision noise.\n"
)
HOUR_WORDS = ("golden-hour", "golden hour", "blue-hour", "blue hour", "dusk", "twilight", "sunset", "lamplight", "after dark")


def test_a_neutral_hour_sheet_leaves_the_style_hour_out_and_keeps_its_palette_materials_and_optics():
    # a place sheet is the reference of every shot made there, so it must not lock them all to dusk
    sheet = prompt.build(shows=SHOWS, style=DUSK, needs={"avoid": "Avoid: {avoid}"}, neutral_hour=True)

    assert not [word for word in HOUR_WORDS if word in sheet.lower()]
    assert sheet == (
        f"{SHOWS}\n\n"
        "Wide photographic frames at eye level along stone quays.\n"          # Drawn: the sentence that names the hour goes whole
        "Warm-cool balance: ivory stone, sand, and brass; greens stay restrained.\n"   # Colours: only the tones that name it
        "Cinema prime optics with gentle highlight roll-off. Honed stone and timber grain render crisply.\n\n"
        "Avoid: Baked-in text, logos, or night-vision noise."                 # what to avoid stays whole
    )

    # Every other prompt of the same style keeps its hour, byte for byte
    scene = prompt.build(shows=SHOWS, style=DUSK, needs={})
    for part in ("Drawn", "Colours", "Finish"):
        assert prompt.parts(DUSK)[part] in scene
    assert "deep dusk blue skies meet amber lamplight" in scene and "Low golden-hour raking sun" in scene

    # A part that names no hour stays byte for byte; a part that holds nothing else is left out
    assert prompt.build(shows="x", style=FELT, needs={}, neutral_hour=True) == prompt.build(shows="x", style=FELT, needs={})
    assert prompt.build(shows="x", style="## Drawn\nCut from felt.\n\n## Colours\nIndigo dusk.\n", needs={},
                        neutral_hour=True) == "x\n\nCut from felt."


PEOPLE = (
    "## Drawn\nCandid photography at eye level. One real person in medium close-up, eyes a third of the way down. "
    "Real hands enter from a frame edge to place, pour or press.\n\n"
    "## Colours\nWarm amber tones, natural warm skin with faint redness, grey fabrics.\n\n"
    "## Finish\nPhone lens near 26mm. One warm lamp, near 3000 kelvin, wraps the near cheek. Fine mist hangs in the light; "
    "human figures hold natural posture, while stone and heavy cloth show real wear. Visible pores, fine peach fuzz, "
    "real knit and cotton weave.\n\n"
    "## Avoid\nBaked-in text, logos.\n"
)


def test_a_nobody_sheet_leaves_the_style_people_out_and_keeps_its_lens_light_palette_and_materials():
    # place sheets drew a stranger, hands or an invented product from the style's people words
    sheet = prompt.build(shows=SHOWS, style=PEOPLE, needs={"avoid": "Avoid: {avoid}"}, nobody=True)

    assert sheet == (
        f"{SHOWS}\n\n"
        "Candid photography at eye level.\n"                    # a sentence led by a person or their hands goes whole
        "Warm amber tones, grey fabrics.\n"                     # the palette loses only its skin tone
        "Phone lens near 26mm. One warm lamp, near 3000 kelvin. Fine mist hangs in the light; "
        "stone and heavy cloth show real wear. Real knit and cotton weave.\n\n"   # body clause & dangling `while` go
        "Avoid: Baked-in text, logos."
    )
    scene = prompt.build(shows=SHOWS, style=PEOPLE, needs={})   # every other prompt keeps the people, byte for byte
    assert all(prompt.parts(PEOPLE)[part] in scene for part in ("Drawn", "Colours", "Finish"))
    assert prompt.build(shows="x", style=FELT, needs={}, nobody=True) == prompt.build(shows="x", style=FELT, needs={})


def test_a_physical_occlusion_join_compiles_as_one_camera_move_without_wipe_words():
    # "door jamb wipes in" came back from the model as a split frame behind a dark bar
    shots = [{"seconds": 3.5, "seen": "The host walks down the pontoon."},
             {"seconds": 1.7, "seen": "Water ripples against quay stone."},
             {"seconds": 3.5, "seen": "Sheer curtains stir in the living room."}]

    def join(anchor: str, kind: str = "physical_occlusion") -> str:
        out = prompt.clip(shots, [], joins=[{"after_shot": 2, "kind": kind, "anchor": anchor, "sound_bridge": "harbour to hush"}])
        return next(line for line in out.splitlines() if line.startswith("Join "))

    assert join("door jamb wipes in") == (
        "Join 5.2s (physical_occlusion): the camera passes close behind the door jamb, which fills the whole frame "
        "for a moment, then comes out into the next shot in one continuous move; Audio: harbour to hush.")
    assert "behind the dark timber doorway column, which" in join("dark timber doorway column")
    assert "behind Mara's door, which" in join("Mara's door wipes across, split frame")
    assert "behind a foreground object, which" in join("wipe")
    assert "behind the living room, which" in join("wipe into the living room")
    assert "behind the mug and kettle, which" in join("split frame of mug and kettle")
    for anchor in ("door jamb wipes in", "a pillar wipes past", "split-screen pillar", "wiping column"):
        assert not prompt.WIPE_RE.search(join(anchor)), anchor
    # Other kinds of join keep their anchor as written
    assert join("water glint to ripples", "motivated_cut") == \
        "Join 5.2s (motivated_cut): water glint to ripples; Audio: harbour to hush."


def test_realism_tiers_resolve_tier_specific_cues_and_keep_legacy_realism_cues_compatible():
    tiered_needs = {
        "order": "ctlt",
        "realism_tiers": {
            "ugc_raw": ["Raw unedited consumer-camera capture with visible enlarged pores and bright window daylight."],
            "documentary_studio": ["Documentary studio capture with visible natural pores under motivated studio light."],
            "editorial_cinema": ["Cinema-camera optical depth, tactile material texture, natural proportions under motivated light."],
        },
        "model_bias_fix": [
            {
                "text": "Accurate neutral daylight white balance with uniform forehead and cheek skin texture.",
                "omit_tiers": ["editorial_cinema"],
            },
            {
                "text": "Clean optical grain preserving motivated lighting palette.",
                "tiers": ["editorial_cinema"],
            },
        ],
    }

    ed = prompt.build(
        shows="Elena pauses on the limestone terrace at twilight.",
        style=PHOTO_CINEMA,
        needs=tiered_needs,
        meta={"medium": "photography", "realism_tier": "editorial_cinema"},
    )
    assert "Cinema-camera optical depth" in ed
    assert "Clean optical grain preserving motivated lighting palette." in ed
    assert "consumer-camera" not in ed.lower()
    assert "window daylight" not in ed.lower()
    assert "enlarged pores" not in ed.lower()
    assert "neutral daylight white balance" not in ed.lower()

    doc = prompt.build(
        shows="Elena speaks calmly at a wooden studio table.",
        style=PHOTO_CINEMA,
        needs=tiered_needs,
        meta={"medium": "photography", "realism_tier": "documentary_studio"},
    )
    assert "Documentary studio capture" in doc
    assert "consumer-camera" not in doc.lower()
    assert "neutral daylight white balance" in doc

    ugc = prompt.build(
        shows="Elena speaks casually into the lens.",
        style=PHOTO_CINEMA,
        needs=tiered_needs,
        meta={"defaults": {"realism_tier": "ugc_raw"}},
    )
    assert "consumer-camera" in ugc.lower()
    assert "enlarged pores" in ugc.lower()

    none_out = prompt.build(
        shows="Elena stands in an illustrated courtyard.",
        style=PHOTO_CINEMA,
        needs=tiered_needs,
        meta={"medium": "photography", "realism_tier": "none"},
    )
    assert "Cinema-camera" not in none_out
    assert "consumer-camera" not in none_out.lower()
    assert "pores" not in none_out.lower()
    assert "white balance" not in none_out.lower()
    assert "Clean optical grain" not in none_out

    # Legacy model with single `realism_cues` list remains 100% backward compatible
    legacy_needs = {"realism_cues": ["Visible skin pores and natural complexion."]}
    legacy_out = prompt.build(
        shows="Elena smiles softly.",
        style=PHOTO_CINEMA,
        needs=legacy_needs,
        meta={"medium": "photography"},
    )
    assert "Visible skin pores and natural complexion." in legacy_out


@pytest.mark.parametrize("phrase", [
    "small and whole",
    "middle distance",
    "walks away",
    "in profile",
    "from behind",
    "silhouette",
])
@pytest.mark.parametrize("tier", ["ugc_raw", "documentary_studio", "editorial_cinema"])
def test_wide_and_distant_framing_suppresses_closeup_facial_pores_across_all_tiers(phrase, tier):
    needs = {
        "realism_tiers": {
            "ugc_raw": ["Raw unedited consumer-camera capture with visible enlarged pores and peach fuzz."],
            "documentary_studio": ["Documentary studio capture with visible natural pores and limbal ring."],
            "editorial_cinema": ["Cinema-camera optical depth and tactile material texture under motivated light."],
        },
        "model_bias_fix": [
            {
                "text": "Preserve candid skin texture with visible pores intact.",
                "omit_tiers": ["editorial_cinema"],
                "close_up_only": True,
            },
        ],
    }
    out = prompt.build(
        shows=f"Elena crosses the stone pier, {phrase}, beside the quiet harbour.",
        style=PHOTO_CINEMA,
        needs=needs,
        meta={"medium": "photography", "realism_tier": tier},
    )
    assert "pores" not in out.lower()
    assert "peach fuzz" not in out.lower()
    assert "limbal ring" not in out.lower()
    if tier == "editorial_cinema":
        assert "Cinema-camera optical depth" in out


def test_opening_frame_reference_binding_emits_explicit_image_1_cue_and_locks_only_people_sheets():
    needs = {
        "names": {"picture": "Image {n}"},
        "reference_lock": "{shows}. Preserve exact facial structure and wardrobe",
    }
    pictures = [
        {"role": "reference", "opening_frame": True, "people": False, "shows": ""},
        {"role": "reference", "lock": True, "people": True, "name": "Elena", "shows": "shows Elena from three sides"},
        {"role": "reference", "lock": True, "people": False, "name": "Marina", "shows": "shows the Marina from three sides"},
    ]
    built = prompt.build(shows="Shot 1, 0 to 5 s: Elena walks along the pier.", style=FELT, needs=needs, pictures=pictures)
    assert built.startswith(
        "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light. "
        "Image 2 shows Elena from three sides. Preserve exact facial structure and wardrobe. "
        "Image 3 shows the Marina from three sides.\n\n"
    )
    assert built.count("Preserve exact facial structure") == 1, "reference_lock applies to human Cast sheet only, never Image 1 or places"

    ordinal = prompt.build(
        shows="Shot 1, 0 to 5 s: Elena walks along the pier.",
        style=FELT,
        needs={"names": {"picture": "the {nth} reference picture"}},
        pictures=[{"role": "reference", "opening_frame": True, "people": False, "shows": ""}],
    )
    assert ordinal.startswith(
        "The first reference picture is the opening frame of this clip: "
        "open directly on the first reference picture's exact framing, subjects, and light.\n\n"
    )


def test_multi_shot_cinema_clip_compiles_timed_blocks_joins_and_omits_absent_fields():
    shots = [
        {
            "seconds": 4,
            "scale": "ews",
            "seen": "Harbor wakes at dawn under soft mist.",
            "camera": "slow push in",
            "lighting": "low golden raking sun",
            "sound": "gentle water lapping against stone",
        },
        {
            "seconds": 3.5,
            "scale": "ms",
            "seen": "Elena steps onto the limestone pier.",
            "camera": "steady lateral track.",
        },
        {
            "seconds": 6.5,
            "scale": "macro",
            "seen": "Espresso crema settles inside warm porcelain.",
            "lighting": "warm amber side lamp.",
            "sound": "crisp ceramic clink.",
        },
    ]
    # Intentionally pass joins out of order to verify deterministic chronological sorting.
    joins = [
        {
            "after_shot": 2,
            "kind": "match_cut",
            "anchor": "curved brass railing echoes porcelain rim.",
        },
        {
            "after_shot": 1,
            "kind": "motivated_cut",
            "anchor": "Elena enters frame left toward the pier.",
            "sound_bridge": "water swells 0.3s into footsteps.",
        },
    ]
    assets = [{"name": "Elena", "what": "host, thirties", "signature": "cream linen jacket"}]
    vs_needs = {"video_syntax": {"single_shot": "prose", "multi_shot": "timed_cuts"}}

    for needs in (None, vs_needs):
        out = prompt.clip(
            shots,
            assets,
            needs=needs,
            joins=joins,
            continuity_ref="take-1: hold damp stone and dawn horizon light.",
        )
        lines = out.splitlines()
        assert lines[0] == (
            "[0–4s] Harbor wakes at dawn under soft mist. "
            "Camera: slow push in. Light: low golden raking sun. Sound: gentle water lapping against stone."
        )
        assert lines[1] == "[4–7.5s] Elena steps onto the limestone pier. Camera: steady lateral track."
        assert "Light:" not in lines[1] and "Sound:" not in lines[1]
        assert lines[2] == (
            "[7.5–14s] Espresso crema settles inside warm porcelain. "
            "Light: warm amber side lamp. Sound: crisp ceramic clink."
        )
        assert "Camera:" not in lines[2]
        assert lines[3] == (
            "Join 4s (motivated_cut): Elena enters frame left toward the pier; "
            "Audio: water swells 0.3s into footsteps."
        )
        assert lines[4] == "Join 7.5s (match_cut): curved brass railing echoes porcelain rim."
        assert "Audio:" not in lines[4]
        assert lines[5] == "Continuity: take-1: hold damp stone and dawn horizon light."
        assert lines[6] == "Elena, host, thirties, with cream linen jacket."
        assert "HARD CUT" not in out


def test_clip_audio_mode_native_silent_and_speech_behave_deterministically():
    shots = [
        {"seconds": 4, "scale": "ms", "seen": "Elena speaks softly to a guest across the terrace.", "camera": "slow dolly"},
        {"seconds": 4, "scale": "cu", "seen": "Lantern flame flickers in the breeze."},
    ]
    needs = {
        "video_syntax": {
            "single_shot": "prose",
            "multi_shot": "timed_cuts",
            "talking_head_cue": "Frame at medium close-up before speaking.",
        }
    }

    native = prompt.clip(shots, [], needs=needs, has_people=True, audio_mode="native")
    assert "diegetic foley" in native.lower()
    assert "ambience" in native.lower()
    assert "no background music" in native.lower()
    assert "no spoken narration" in native.lower()
    assert "subtitles" in native.lower()
    assert "Speech:" not in native
    assert "Frame at medium close-up" not in native

    silent = prompt.clip(shots, [], needs=needs, has_people=True, audio_mode="silent", says="Ignored line.")
    assert "silent" in silent.lower()
    assert "no background music" in silent.lower()
    assert "Speech:" not in silent and "Ignored line." not in silent
    assert "Frame at medium close-up" not in silent

    speech_with_says = prompt.clip(
        shots, [], needs=needs, has_people=True, audio_mode="speech",
        says="Welcome home.", delivery="warm and calm", language="en",
    )
    assert 'Speech: the person in the frame says these words to the camera in English, in one take. Tone: warm and calm. The words: "Welcome home."' in speech_with_says
    assert "No music and no subtitles. The only sound is the voice." in speech_with_says

    speech_no_says = prompt.clip(shots, [], needs=needs, has_people=True, audio_mode="speech")
    assert "spoken dialogue" in speech_no_says.lower()
    assert "no background music" in speech_no_says.lower()


@pytest.mark.parametrize("scale", ["ews", "ws"])
def test_wide_shot_scale_informs_wide_framing_suppression_and_talking_head_risk(scale):
    needs = {
        "realism_tiers": {
            "ugc_raw": ["Raw unedited consumer-camera capture with visible enlarged pores and peach fuzz."],
            "documentary_studio": ["Documentary studio capture with visible natural pores and limbal ring."],
            "editorial_cinema": ["Cinema-camera optical depth and tactile material texture under motivated light."],
        },
        "video_syntax": {
            "single_shot": "prose",
            "multi_shot": "timed_cuts",
            "talking_head_cue": "Frame at medium close-up with crisp pores.",
        },
    }
    shots = [{"seconds": 5, "scale": scale, "seen": "Elena speaks calmly beside the stone quay."}]
    shows = prompt.clip(shots, [], needs=needs, has_people=True)
    assert "medium close-up" not in shows.lower(), "wide scale suppresses talking-head close-up cue"
    assert prompt.wide_talking_head_risk(shots, has_people=True) is True
    assert prompt.wide_talking_head_risk([{"seconds": 5, "scale": "cu", "seen": "Elena speaks calmly."}], has_people=True) is False

    for tier in ("ugc_raw", "documentary_studio"):
        built = prompt.build(
            shows=shows,
            style=PHOTO_CINEMA,
            needs=needs,
            meta={"medium": "photography", "realism_tier": tier},
            scales=[scale],
        )
        assert "pores" not in built.lower()
        assert "peach fuzz" not in built.lower()
        assert "limbal ring" not in built.lower()

    # Close-up scale keeps realism cues even when Style Drawn mentions a wide shot.
    wide_style = "## Drawn\nWide shot documentary photography.\n\n## Colours\nNatural.\n\n## Finish\nClean daylight.\n"
    cu_built = prompt.build(
        shows="Elena smiles softly.",
        style=wide_style,
        needs=needs,
        meta={"medium": "photography", "realism_tier": "ugc_raw"},
        scales=["cu"],
    )
    assert "pores" in cu_built.lower()



