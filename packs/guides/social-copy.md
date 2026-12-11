---
guide: social-copy
title: Write-once, adapt-per-network social copy craft, copy rewrite modes, fold hooks, split-URL discipline, alt text, and BHS ijekavian guardrails.
evidence: Compiled on 2026-12-08 for ADR-0015 (first-class social copy, multi-platform Channel Catalog in packs/sizes/*.yaml, and offline Publish Bundle verification).
---
# Social Copy Craft (Write Once, Adapt Per Network)

Every static **Run** (`social-post`, `social-carousel`, `social-story`) can carry an optional `plan.post` object alongside its visual `items`. Instead of shipping bare PNGs and improvising captions later, write and lint the channel-native post copy inside the plan before any paid generation starts (`plan` `action: check`), then review both visuals and copy together in `out/preview.html` and `out/post.json` before recording a **Verdict**.

## 1. Write-Once, Adapt-Per-Network Workflow

1. **Start from one verified angle and fact base.** Anchor every number, date, product claim, and quote in verified **Account** facts or an ingested source report. Never copy-paste the exact same caption blindly across networks.
2. **Pair copy with the visual — do not echo it verbatim.** On-image copy carries the 3–8 word visual punch; the post caption supplies context, proof, story, and the concrete next step. Keep every figure identical between image and caption so visual verification passes copy alignment.
3. **Adapt natively to each target channel's `post:` rules** declared in `packs/sizes/<channel>.yaml`:
   - Respect hard `max_chars` (counted in `graphemes` on Bluesky and with `url_char_cost: 23` per `http(s)://` link on `x-twitter`) and aim near `recommended_chars`.
   - Use `thread` only on channels where `supports_thread: true` (`x-twitter`, `threads`, `bluesky`); use `first_comment` only where `supports_first_comment: true` (`linkedin`, `instagram`, `facebook`, `x-twitter`).
   - Export LinkedIn multi-slide decks via `linkedin/carousel` (`supports_pdf_carousel: true`) so `render` produces `out/carousel.pdf` automatically.
   - Keep `media_refs` within `max_images` and reference exact `panel` item ids from the plan.

## 2. Copy Rewrite Modes

When drafting or iterating on a variant after a person's feedback or a linter warning, pick the explicit mode that fits the edit:

- **`generate`**: Draft channel-native copy from the verified source angle, **Board** voice, and on-image panel copy. Produce one variant per target network rather than one generic caption.
- **`shorten`**: Tighten a variant to **<= 95%** of its target ceiling (`max_chars` or `recommended_chars`) by cutting throat-clearing, adverbs, and repeated clauses while preserving the hook, concrete numbers, and closing ask.
- **`rephrase`**: Keep the exact verified facts, audience angle, and length band while rewriting sentence structure and wording fresh (prevents repetition across multi-post campaigns and clears reference overlap).
- **`more_casual`**: Shift into direct, conversational first-person speech with shorter sentences and natural rhythm suited to fast social feeds—without adding fake slang or diluting verified facts.
- **`more_formal`**: Tighten into calm, authoritative editorial or executive prose suited to professional networks—concrete, sharp, and human, never stiff corporate jargon or AI clichés.

## 3. Above-the-Fold Hook Craft (`fold_chars`)

Networks with `fold_chars > 0` truncate feed copy behind `...see more` / `... more` (`linkedin`: 210, `facebook`: 140, `instagram`: 125, `youtube`: 120, `tiktok`: 100):

- **Land the opening line inside `fold_chars`.** Put the concrete tension, surprising measurement, or human truth in the first line/paragraph followed by a clean line break so the reader gets the hook before the fold cuts it off.
- **Cut generic warm-ups.** Never open with filler ("In today's fast-paced world…", "Excited to announce…", "Elevate your…", "Unlock the power of…"). Lead with the specific observation, number, or stakes.
- **Inspect the fold line in `out/preview.html`.** The offline preview renders an explicit `...see more` fold divider at `fold_chars` so a person can judge the hook before publishing.

## 4. Split-URL & `first_comment` Discipline

- On networks where `split_url_recommended: true` (`linkedin`, `x-twitter`, `instagram`, `facebook`), keep external `http(s)://` links out of the main post body and place the URL with a brief context line in `first_comment`.
- Keep `source_url` at the top level of `plan.post` to record provenance without forcing an in-body link.
- On `x-twitter`, remember that every `http(s)://` URL consumes a fixed **23 chars** regardless of actual URL length (`url_char_cost: 23`); placing the link in `first_comment` both preserves timeline reach and frees 23 chars in the main post.

## 5. Accessibility & `alt_text` Rules

- On every channel with `alt_text_max > 0`, provide a clear `alt_text` entry keyed by each referenced panel id (`"alt_text": {"p1": "..."}`), staying strictly within `alt_text_max`.
- Describe what is visually present in plain, concrete language: subject, setting, composition, and any meaningful on-image headline or number.
- Never stuff hashtags, raw CSS hex codes (`#ffffff`), or keyword lists into `alt_text`.

## 6. EN + BHS Ijekavian Language Discipline

- **Zero AI clichés and hex leaks:** Every variant is checked against the declarative cliché lists in `packs/static/copy_rules.yaml` and `packs/guides/hook_rules.yaml`, plus CSS hex-token leak detection (`#ffffff`).
- **Strict BHS `ijekavica`:** When an **Account** declares `dialect: "ijekavian"` (Montenegrin / BHS ijekavian), keep every caption, thread item, `first_comment`, and `alt_text` strictly ijekavian (`rješenje`, `vrijeme`, `izvještaj`, `ljepota`, `nježna`, `mjesto`, `bezbjednost`, `povjerenje`, `cijena`, `cijeli`, `dijelovi`, `ovdje`, `uvijek`, `sljedeći`) with exact diacritics (`č, ć, š, ž, đ`) and zero ekavian leaks (`rešenje`, `vreme`, `uvek`, `ovde`).

## 7. `plan.post` JSON Example

Attach `post` alongside `items` in any static plan (`social-post`, `social-carousel`, `social-story`):

```json
{
  "post": {
    "source_url": "https://example.com/benchmarks/2026-roast-curve",
    "variants": [
      {
        "channel": "linkedin",
        "text": "Dropping first-crack airflow by 12% cut bitterness in 9 of 10 blind tastings.\n\nMost teams chase roast temperature when airflow timing drives sweetness. We logged 40 consecutive batches and compared extraction yield across three grinder settings.\n\nKey takeaway: hold steady heat through minute six, then open airflow cleanly.\n\n#specialtycoffee #roasting #qualitycontrol",
        "first_comment": "Full 40-batch tasting log and temperature curves: https://example.com/benchmarks/2026-roast-curve",
        "media_refs": ["p1"],
        "alt_text": {
          "p1": "Editorial studio photograph of a ceramic espresso cup beside roasted coffee beans with headline 'Still warm' and brand logo."
        }
      },
      {
        "channel": "x",
        "text": "Dropping first-crack airflow by 12% cut bitterness in 9 of 10 blind tastings.",
        "thread": [
          "Most teams chase roast temp when airflow timing drives sweetness. Hold heat steady through minute 6, then open airflow cleanly."
        ],
        "first_comment": "Full 40-batch benchmark log: https://example.com/benchmarks/2026-roast-curve",
        "media_refs": ["p1"],
        "alt_text": {
          "p1": "Ceramic espresso cup beside roasted coffee beans with headline 'Still warm'."
        }
      }
    ]
  }
}
```
