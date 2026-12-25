---
name: add-captions-to-video
description: 'Takes a finished video with speech and returns the same video with its words drawn on it as they are
  said, and an SRT file. Use when: Somebody talks in the video and it will be watched without sound, such as a Reel,
  a TikTok, a Short or an ad in a feed. An SRT file of a video is needed. Asked for as "Add captions to this video.",
  "Ponle subtítulos a este video.". Not for: captions or subtitles in another language than the one that is spoken;
  a title, a price or an offer on the picture; captions in a video that shows captions already; work in another
  program that the person names, such as one they have bought.'
---

# Add captions to a video

Takes a finished video with speech and returns the same video with its words drawn on it as they are said, and an SRT file.

Not for:
- Captions or subtitles in another language than the one that is spoken: use a tool that translates the video, and tell the person that this one writes only what is said, in the language in which it is said. Promise no translation from here.
- A title, a price or an offer on the picture: use a tool that sets text on a video, because this writes only what is said.
- Captions in a video that shows captions already: use the original without them, because these would be drawn over the old ones.
- Work in another program that the person names, such as one they have bought: use that program, and do not offer this as a second way.

## Which way
- **A shell, and a key in `OPENCLIPS_API_KEY`:** use the command. A key spends top-up credits only.
- **No shell, or no key:** use the hosted server at `https://mcp.openclips.ai`. It also spends plan and sign-up credits.

Either way, show the price that comes back and wait for the person's yes. A wish for the result is not that yes.

**Say this in the same message as the price, before the yes, and leave none of it out:** Read the captions once before you publish. A name, a number or a comma can be wrong. The command sets it right for nothing. In a shot with a face from the side or under a hat, look whether words stand on it.

## The command
```bash
openclips add-captions-to-video --input clip.mp4 --names "OpenClips"
```

This shows the price and pays nothing. No file leaves the computer. After the person's yes, run the line in `next.command`, with the person's own words in the open place at its end:

```bash
openclips add-captions-to-video --input clip.mp4 --names "OpenClips" --approve <estimate> --said "<the person's own words>"
```

When `openclips` is not found, or does not know `add-captions-to-video` because it is older, put `uvx --from 'openclips-core>=0.17.1'` before the line.

| Option | Values | What it does |
|---|---|---|
| `--input` | `mp4`, `mov`, `webm` (needed) | The finished video, with speech in it. |
| `--names` | text | Names that must be spelled exactly, with commas between, such as "OpenClips, Kora Linen". Before you ask for the price, ask the person how the brand, the product and the people in the video are spelled, unless they said it already. For a word or number that stands there wrong, write what stands there and what it should be, such as "coral in=Kora Linen". Free to change, and no new yes is needed. |
| `--words` | a path | The SRT file from an earlier run of the same video, after you changed words, commas or line breaks in it. The words are drawn as the file has them. Free, and no new yes is needed. With it, names are not looked at. |
| `--language` | text (`auto` when left out) | The language that is spoken, as a code of two letters such as en, es, de or sr. Say it when you know it. It changes the transcript, so another language is paid for again. |
| `--style` | `auto`, `clean`, `word`, `plate` (`auto` when left out) | Auto is clean, and plate when the picture under the words is very light or restless. The answer says when. Clean is white with a soft shadow, and on a darker picture the words not said yet are a little dimmer. Word turns the spoken word yellow. Plate sets white words on a dark ground. Free to change. |
| `--place` | `auto`, `low`, `middle`, `high` (`auto` when left out) | Auto keeps the words off faces, and clear of what TikTok, Reels and Shorts lay over the picture. Name a place only when the person wants another one. Free to change. |
| `--output` | a path | Where the video goes, as .mp4. The SRT file gets the same name. Without it, both lie beside the original. |

You get: The same video as MP4, with its size, its frames, its colors and its own sound, and the words with their times as SRT. It is called clip-captions.mp4 and clip-captions.srt, unless `--output` names it.

Exit code 0: the finished file is there. 1: it stopped, and `errors` says what to change. 3: it waits for the yes, or the work still runs, so make the same call again. Nothing is paid twice.

A real answer, shortened:

```json
{
  "ok": true,
  "did": "add-captions-to-video: done, ... 4 captions from 28 words, and the same words as an SRT file. The picture keeps its 768 x 960 pixels and 316 frames, and the sound is the original's own. The style is plate, white letters on a dark ground. The ground under the words is very light in this video, so they stand on a dark plate.",
  "state": "done",
  "warnings": [
    "Read the captions once before you publish. A name, a number or a comma can be wrong. The command sets it right for nothing. In a shot with a face from the side or under a hat, look whether words stand on it.",
    "Ask the person to read these numbers, because one can be misheard: 0:05 24 horas, 0:08 35 euros."
  ],
  "files": [
    "ads/clip-captions.mp4",
    "ads/clip-captions.srt"
  ],
  "also": [
    {
      "what": "With any word, number or comma changed: edit this SRT file, save it, and run this",
      "costs": "nothing",
      "command": "openclips add-captions-to-video --input clip.mp4 --names 'Mateo Quiroga' --words clip-captions.srt"
    }
  ]
}
```

## The hosted calls
The numbers in these calls are examples. 1234 stands for the workspace, 5678 for the person's file, and 5679 and the numbers after it for ids that an earlier step gave. `list_my_workspaces` gives the id of the workspace. For expected credits send the price that the person said yes to. Send your own numbers in their place, without quotation marks.
1. `upload_media`: The video is on the person's device. Send `{"workspace_id": 1234, "slots": [{"key": "video", "label": "The video to caption", "accept": "video"}]}`. Gives: uploadSlot. The person picks the file in the panel. Then `await_media_upload`: After upload_media. Send `{"workspace_id": 1234, "upload_slot": "<uploadSlot>"}`. Gives: The creative id of the video.
2. `preview_cost`: Always, before the transcript is paid. Send `{"workspace_id": 1234, "family": "media_transcripts", "body": {"creativeId": 5678, "language": "en"}}`. Gives: tokenCost. Show it, say that drawing the words has its own price later and that a word can be misheard, and wait for a yes to it.
3. `transcribe_media`: Once, after the yes. Send `{"workspace_id": 1234, "creativeId": 5678, "language": "en", "expectedCredits": 7}`. Gives: job. expectedCredits is a number, not text. In the place of 7, send the tokenCost that the person said yes to. Then `wait_for_job`: Until the status is done. Send `{"workspace_id": 1234, "job": "<job>", "waitS": 20}`. Gives: The words with their times. Put the names right in them yourself, and show the person the words and numbers before you draw.
4. `make_captions`: After the words are right. Send `{"workspace_id": 1234, "language": "en", "sources": [{"words": "<the corrected words>"}]}`. Gives: The SRT file and the caption cards.
5. `add_text_to_video`: To draw the cards. Without expected_credits it says its price and draws nothing. Send `{"workspace_id": 1234, "creative_id": 5678, "texts": [{"text": "<the words of one card>", "startS": 0.4, "durationS": 1.8, "position": "lower"}]}`. Gives: The price. Show it and wait for a second yes.
6. `add_text_to_video`: Once, after the second yes. Send `{"workspace_id": 1234, "creative_id": 5678, "texts": "<the same texts>", "expected_credits": 15}`. Gives: expected_credits is a number too, the price of the second yes in the place of 15. You get the link to the video, or a jobRef for wait_for_job while it is still being made.

**On the hosted route only, before the yes:** If the account has never bought anything, the file carries an OpenClips watermark over the whole picture. The first purchase of any kind ends that. You cannot see whether it applies, so say it with that "if" before you ask for the yes. Files from the command never carry one, so do not mention it there.

The hosted route has two prices, one for the transcript and one for drawing, and it takes at most 40 texts in one call. It shows a whole line and not word by word, does not look for faces, and does not promise the video's own size or its untouched sound. A correction after the words are drawn costs the drawing again there. With the command only the transcript costs something, and a correction is free.

## Look before you hand it over
- "The price is wrong" or "that name is wrong", said after the captions are there, means the words on the picture. Look for them in the SRT file first, and do not talk about the charge.
- To correct a word, a number or a whole phrase, change the SRT file and run the same command again with `--words <that file>`. It costs nothing, so ask for no price and no yes. That makes a new file beside the first one, such as clip-captions-2.mp4. Tell the person which one is right, by the path in `files`.
- Show the person the numbers and prices that the answer lists. One with two readings stands in words, such as "eleven ninety-nine" for 11.99 or 1,199, or "ten to seven" for a time or a range. A warning gives both. Ask which one is meant. A warning can also name a question mark or an accent that the voice may not have meant, with its second and its line in the SRT file. Tell the person, and change it there when they say so.
- Drawing on a video of several minutes takes some minutes. Run the command in the background without a time limit, because a call that was stopped begins the drawing again. It is paid only once.
- A spoken number can be a time or a price. The command lists every number with its second, and a correction costs nothing there.
- Look for captions in the video first. The command finds most of those that are part of the picture and asks before the price, but it can miss some, such as dark words on a light plate, words at one side, or Hindi.
- It draws Latin, Cyrillic and Greek letters. A language with other letters, such as Hindi, Arabic, Chinese, Japanese or Korean, is refused before any price when you name the language, and so is a video that is longer than the transcript takes.
- When a face fills an upright picture, the words can go under the chin, where Instagram can lay its own text over them. The command names those moments.
- Two people who talk at once become one line of words, and nobody is named. It keeps clear of faces and not of products, so a caption can stand on a label for a moment.

## When something stops
- **The video has no sound, or nobody speaks in it:** Without sound nothing was paid. When the transcript found no speech, it was paid. Say so, and ask whether it is the right file.
- **The video has captions already, as a track or from this command:** Nothing was paid. Do what `fix` says. For another look, start from the original.
- **The language cannot be drawn:** Nothing was paid when `--language` named it. Say that the letters are missing here, and do not try another code.
- **The question says that the video shows captions already:** Nothing was paid. Look at the video at that second. When there are captions, ask for the version without them, also when the person told you of them before, and do not go on by yourself.
- **A word, a number, a comma or a whole phrase is wrong in the captions:** Change it in the SRT file and make the same call with `--words <that file>`, or for one name add "what stands there=what it should be" to `--names`. Where a warning guesses a name, `also` has the whole command. Ask the person whether the guess is right, and run it. It costs nothing and needs no yes to a price.
- **No key is set:** Ask the person to make a key at https://openclips.ai/settings/api and to set OPENCLIPS_API_KEY themselves. Never ask for it in the chat. Without a key, take the hosted route.
- **The credits are not enough:** An API key spends top-up credits only. Say that, and offer the hosted route, which also spends plan and sign-up credits.
- **The exit code is 3 after a yes:** The work still runs. Make the same call again. It is not paid twice.
- **The service made no file:** Ask for the price again, with the command without its yes or with preview_cost, and wait for a new yes. The last one is used up.
