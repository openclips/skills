---
guide: static
title: Agency-grade AI-native static creative direction, preset selection, copy craft, logo strategy, and visual verification.
evidence: Compiled from OpenClips production single-pass image presets, art direction rules, and multi-vertical static quality testing (2026-12-07).
---
# Static Creative Direction (AI-Native Compose + Kit Layouts)

Static formats (`social-post`, `social-story`, `social-carousel`, `video-thumbnail`) support **two cohesive modes**:

1. **AI-Native Full-Composition (`mode: compose` / `mode: rerender` on `image` items, paired with a clean layout-less `panel`):**
   - Best for graphic/promo/bento/stat/comparison/infographic/SaaS/travel-deal creatives where the image model composes custom graphic structure directly from a structured Art Director Spec (`preset`, `vertical`, `composition`), tailored to the brand's palette, typography voice, material world, and category archetype.
   - **Logo Axis Discipline (MANDATORY):** Match `panel.logo_placement` (`top-center`, `bottom-center`, `top-left`, `top-right`, `bottom-left`, `bottom-right`, or `auto`) to the composition's typographic grid:
     - Use **`top-center`** (or **`bottom-center`**) on centered/symmetrical layouts and **`instagram/story` (9:16)** — the prompt automatically reserves a clean header band below the Story safe-zone UI bar so the brand mark shares the headline's vertical axis with generous breathing space.
     - Use **`top-left`** on flush-left editorial hierarchies.
     - Never force a side-corner stamp (`top-right`) onto the shoulder of a centered headline.
   - Brand logos route automatically through the **Logo Draw-Gate + Pixel-True Code Compositor** (avoiding faces, covered UI chrome, and detected high-contrast text via OpenCV stroke masking, preferring clean monochrome recolor + soft optical shadow over boxy dark pills on refined scenes).
   - Only with optional analysis already available and approved, run `render` (`action: verify`, `critic: true`) to transcribe every rendered word (verbatim copy + BHS diacritics `č, ć, š, ž, đ`), audit `logo_aligned_with_layout`, check dead edge bands, verify logo/subject/anatomy fidelity, and **automatically attempt a `$0` Logo Rescue** (re-aligning or moving the logo to `top-center`/calm slot) before recommending a paid `<=300`-word **Quiet Re-Render Brief**.

2. **Kit HTML Layouts (`layout` on `panel` items, paired with text-free `image` `mode: photo`):**
   - **Preferred for quiet luxury real estate, architectural editorial, refined hospitality, and minimal brand photography** (`over-picture`), as well as deterministic text-only slides (`quote-card`), uniform multi-slide carousels (`carousel-slide`), and exact programmatic typography (`thumbnail-hero`).
   - Because `over-picture` sets every character in authentic bundled `kit/fonts/` (`Inter`, `Baskervville`, `Cormorant Garamond`) and locks logo, headline, and URL onto ONE deterministic shared grid, it eliminates AI-invented fake fonts and logo-headline drift completely on quiet luxury photography.

## Creative Director Contract (Psychologist + Art Director)

Before writing a static plan:
1. **Pick a vertical-fitted preset from `packs/static/presets.yaml`** — never default every brand to the same photo+dark-gradient overlay:
   - **SaaS / Dev Tools**: `statistics-data`, `comparison-table`, `problem-solution`, `bold-type`, `social-proof`
   - **Travel / eSIM / Tourism**: `travel-destination`, `travel-itinerary`, `travel-deal`, `notification`, `social-proof`, `comparison-table`
   - **Real Estate**: `real-estate-exterior`, `real-estate-location`, `real-estate-day-night`, `real-estate-materials`, `editorial`
   - **Healthcare / Pharma B2B**: `press-editorial`, `statistics-data`, `mission-values`, `comparison-table`, `bold-type`
   - **Skincare / Beauty / UGC**: `beauty`, `ugc`, `influencer`, `exploded-view`, `in-context`, `ecommerce-in-hand`
   - **Consumer Hardware / Coffee**: `ecommerce-infographic`, `product-hero`, `store-banner`, `in-context`, `asmr-macro`
2. **Copy & CTA Craft (Rival Substitution Test)**:
   - Headlines name the human truth, concrete tension, or sharp payoff in 3–8 words — never cliché openers ("Elevate your…", "Unlock the power of…").
   - Match headline framing to buyer awareness (`brief.awareness_stage`, `packs/guides/hooks.md` item 19): cold stages (`unaware` / `problem_aware` / `solution_aware`) lead with lived tension, checkable symptom, or category proof rather than a brand pitch; `product_aware` addresses a real objection by name; `most_aware` puts the verified offer directly in the headline.
   - Most awareness/editorial statics carry **no CTA button**. When a CTA fits, write a brand-specific next step ("Istraži stanove", "Check coastal slots", "See PID precision") — never stock fillers ("Shop Now", "Learn More", "Saznajte više", "Kupi sada").
   - Every stat, price, review count, distance, and certification must come verbatim from verified Account facts. Never fabricate figures.
   - For Montenegrin / BHS `ijekavian` Accounts, enforce strict **ijekavica** (`rješenje`, `vrijeme`, `izvještaj`, `ljepota`, `nježna`, `mjesto`, `bezbjednost`, `povjerenje`, `cijena`, `cijeli`, `dijelovi`, `ovdje`, `uvijek`, `sljedeći`) and exact diacritics (`č, ć, š, ž, đ`).
3. **Subject Isolation**:
   - On product-only, architectural, or typographic statics, set `no_people: true` (or omit person assets) so style moodboards never inject unrelated human presenters into the frame.
4. **Visual Verify & Quiet Re-Render Discipline**:
   - Run `render` with `action: verify` and inspect every finished PNG visually.
   - If a render has garbled text, dropped diacritics, a mangled logo, dead bottom band, or framing clash, re-render once with `mode: rerender` (which switches to the declarative `retry_default` model and compiles a focused `<=300`-word positive brief + pixel-true code logo composite).
