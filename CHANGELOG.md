# Changelog

All notable changes to **OpenClips** are documented in this file.

## [Unreleased]

## [0.19.0] - 2026-12-27

Three OpenClips commands work on a file that you have for nothing, on your own computer, with no key, no account and no credits.

### Added

- `openclips edit-video-file` does the ordinary jobs on a video file: cut parts on the exact frame, join clips of different sizes, rates and sound, make a file fit in a size such as 10 MB, take the sound out as MP3, WAV or M4A, take it away, or make a GIF. Films from a phone keep their turn, their uneven rate and, in a cut, their high dynamic range. Each file is measured before you get it, and the original is never changed.
- A skill of the same name, for agents with a shell and for agents on the hosted server.

### Changed

- `openclips add-captions-to-video` hears the words on your computer now, with an open speech model that it fetches once, about 520 MB. It needs no key and has no price. On 13 clips in English, Spanish and German about 5 of 100 words came out otherwise than in the paid transcript, nearly all names and spoken numbers. In languages such as Croatian, Czech or Greek one word in three was wrong when we tried it, and the command says so. The paid transcript stays with `--where service`, and one that you paid for before is still used for nothing.
- `openclips remove-background` cuts out what stands out in a photo on your computer now, with an open model of about 140 MB, and `--subject` is no longer needed. It does not know names, so a bowl beside the jug stays too. The paid way keeps the one thing that you name: `--where service --subject "..."`.
- A computer that cannot run a model shows the price of the paid way and waits for a yes. Nothing is ever paid by itself.
- A command that works on videos fetches ffmpeg by itself when the computer has none.
- The commands start on Windows without WSL. The free ones were run there once from end to end.

### Fixed

- `add-captions-to-video` draws its captions with the ffmpeg that we fetch for a Mac. Before, it said that nothing could be drawn on the video.
- A name that you give and that is written another way in only one place of the captions is named there, and a price that is said in words, such as "doce con cincuenta", is listed among the numbers to check.

## [0.18.0] - 2026-12-27

OpenClips looks at a finished film more closely before it calls it ready, and a photo can move as if a hand held the phone.

### Added

- **OpenClips reads the words of a film before it calls the film ready.** `render verify` fails a film whose words run out of their box or the frame for over a second, or stay on top of other words, and names the words and the second. Words that are hard to read against what is behind them are named as a warning, since a year behind a chart is faint on purpose. It reads the page in the browser that draws it, while the film is drawn, and needs nothing new on your computer. When it could not read a film to its end, it says so and never calls the words fine. Contrast is read at five moments of a film, and words that a scene draws on a canvas are not read.
- **A film that flashes more than three times a second fails**, because that can start a seizure. When the flashes are in your footage, it is a warning.
- A title or an object that jumps for a frame or two and is back is a point to look at. Before, only a jump of the whole picture was.
- `camera: "handheld"` in `edit.visuals` moves a photo or a clip as a real hand held the phone, from a recording and with no edge showing.

### Fixed

- A paid transcript is no longer lost when one of its words has no time.
- **A sound that should follow a clip is refused when the model is never sent the clip.** With the OpenClips key an `sfx` item with a `ref` was made from its words alone and paid all the same, with no word about it. `plan check` now says so before the price, and what to write instead. A Run that you approved before goes on.
- The heading of the `floating-notification-stack` widget can be read on a dark ground too.

## [0.17.1] - 2026-12-25

The OpenClips skills of two ad tools tell an agent in a chat the right calls.

### Fixed

- The calls for the chat in the skills of `ad-variants` and `remake-an-ad` were run from end to end and corrected: each call has its price field, the waiting between two calls is named, and the ad's own sound or your music can be laid under the film there too.

### Changed

- The skills are a little shorter, with the waiting on the line of the call that it belongs to, and they say where the id of your workspace comes from.

## [0.17.0] - 2026-12-25

Two weak points about money are gone from the OpenClips commands that pay for something.

### Fixed

- **Work that a busy service took all the same is found, fetched and paid once.** When the service says that it is too busy, the command looks into your library before it sends anything again. Work that was begun all the same is known by the very files that were sent. When the library cannot be read, nothing is sent, not even after a new yes. This holds for every OpenClips command that makes something in your library. Transcripts and the review of an ad are not covered, because they leave nothing there.
- **When you say that something is wrong, nothing after it is paid before you have said what.** An `again` that names no picture now shows the pictures once more and asks which one, however often the command is called. The same holds when the word came too late for one of them, and when nobody can see whether the next step has begun.
- One case is left: when the library shows such work only after another one was ordered, both are charged. Each answer then says so and names the one too many.
- When you say that something is wrong and the next step was ordered already, the finished file comes with your words, so that somebody looks there.
- A lost file of `upscale-image` and the other commands with one step leads to a new price, and no longer in a circle.

## [0.16.0] - 2026-12-25

Two more OpenClips commands for one job each: cutting one thing out of a photo, and making a small or soft clip larger and clearer.

### Added

- `openclips remove-background --input photo.jpg --subject "the black handbag with its handle"` keeps the one thing that you name, with the photo's own pixels, on transparency, white or a color. Another ground for the same photo costs nothing more. Fine ends of fur and hair can be lost, and in narrow openings a little of the room can stay: look there when the ground is a color.
- `openclips upscale-video --input clip.mp4 --size 1080p` makes a small or soft clip larger and clearer, with its own length, frames and sound. Small letters that the model spells differently are taken from your clip.
- A skill for each of them. `remove-background` works from the command line only, because no hosted call does the same.

### Changed

- Half a cent is rounded up everywhere, so `$0.175` reads `$0.18`.

### Fixed

- When the picture of an earlier step is deleted or changed after the film is made, the finished film is still handed over.
- After a busy answer, a picture that the command made itself is no longer named as a job that was left behind.

## [0.15.0] - 2026-12-25

A new OpenClips command makes a person in a photo speak.

### Added

- `openclips talking-head-from-photo --input anna.jpg --script "..." --voice woman --language en` makes the person in a photo say your script, with a picture for the cover. The voice comes first: a transcript checks its words, you hear it, and only then the film is paid. One yes covers all of it, with a second reading if you do not like the first.
- Flat light on the photo is named before the price, because it is what makes a face look like plastic. With `--light side` the photo gets daylight from one side, and you see that picture before anything else is paid.
- What it cannot do, said with the price or in the skill: nobody but you can judge the voice, closed teeth can look false for moments, and hands can be cut off at the edge. Nobody has run it yet with a person's own recording, in 2k, as a draft or for films over ten seconds, and it says so before the yes.
- A skill of the same name, for agents with a shell and for agents on the hosted server.

### Fixed

- In `video-ad-from-product-link`, `ad-variants` and `remake-an-ad`: after a busy answer, a film could be ordered although the person had asked for another first picture. It never cost more than the yes. Now the picture is made again, or the call stops and pays nothing.
- When the service was too busy, the search for a job that it took all the same also finds a film without words, allows for a clock that is wrong, and is told again with each new price.

### Changed

- The portrait recipe for a presenter asks for daylight from one side and no longer for even light.
- A tool can stop so that the person looks or listens between two paid steps. A time such as `0:03` in the reason for a new try is no longer read as the number of a file.

## [0.14.0] - 2026-12-25

Three more OpenClips commands, for ads: one from the link of a product page, new openings for a finished ad, and a new ad with the cuts of one that you like.

### Added

- `openclips video-ad-from-product-link --link https://shop.example.com/products/assam` reads the page for nothing, takes the product's photo and one fact from the page, and makes one upright film of eight to twelve seconds: an action that proves the fact, the words of the ad and an end with your brand and address. The first line has to be the page's own sentence.
- It stops after the first frame, so that a wrong picture is found before the clip is paid. One yes covers both steps. With `--photos`, `--brand`, `--product` and `--fact` it opens no page, for shops that let no program in.
- What the ad from a link cannot do, said beside the price: small print on a pack can turn into false letters, the film can be almost silent, a wrong first frame is paid too, and products that open or fold often come out wrong.
- `openclips ad-variants --input ad.mp4` gives up to five versions of a finished ad with new first seconds. Every frame and sound after them stays, and the command measures that before it hands a file over. In our tests three of ten openings were wrong, so order two and choose.
- `openclips remake-an-ad --input example.mp4 --photos pot.jpg` makes a new ad with the cuts and the pace of an example, with your product and your words. The example never leaves your computer, and nothing of its pictures, people, words or music is taken. In our last test one of four films could not be published.
- A skill for each of them, for agents with a shell and for agents on the hosted server.

### Fixed

- `change-anything-in-a-video` takes a permission that was withdrawn, revoked or has expired for a no.

### Changed

- The hosted calls in every skill show ids and prices as numbers, as the server takes them.

## [0.13.0] - 2026-12-25

Three more OpenClips commands for one job each: a video in every shape for free, an image ad in other languages, and a longer clip.

### Added

- `openclips resize-video-for-every-format --input clip.mp4 --formats "9:16, 1:1, 4:5"` gives one file for each shape, with the person or product in the frame and no words cut off. It runs on your computer, costs nothing and needs no key. It chooses the frame by itself, so look at each file once, and name the place with `--focus` where it stands wrong. Two small open models come with the package for this (7 MB).
- `openclips translate-image-ad --input ad.png --languages de,fr,es` gives the same ad back once for each language. You see every translated line together with the price. Outside the texts each picture keeps the ad's own pixels, and every word is read back and compared. The reader is fetched once, 13 MB from Hugging Face. Latin letters only.
- `openclips extend-video --input pour.mp4 --what "She sets the pot down" --seconds 5` goes on in the same shot. Your own part stays frame for frame, with its sound. The new seconds are invented: a small mark can appear on plain clothes, and the model can cut to another view, which the answer names.
- A skill for each of them, for agents with a shell and for agents on the hosted server.

### Changed

- When a tool has several paid steps, a later refusal names what was paid for before, and the sum of all yeses is said.
- When the service is too busy and turns a paid request away, the command looks whether it left a job behind, and sends it again under the same yes only when it did not.
- More greetings in Spanish are known as weak openings.

## [0.12.0] - 2026-12-25

The third OpenClips command for one job: `openclips change-anything-in-a-video` changes one thing in a finished video.

### Added

- `openclips change-anything-in-a-video --input clip.mp4 --change "Make her shirt red" --people same` gives the same clip back with that one change: a color, an object, the season, or another person whom you describe. It keeps every frame at its moment, each cut, the size and the clip's own sound.
- The colors of what you did not name are brought closer to the original's, and a picture that the model pressed together gets its shape back.
- The answer with the price names the range of lengths that cost the same, so nobody shortens a clip for nothing.
- What it cannot do, said beside the price: the whole clip is drawn anew, so compare faces, hands and small letters with the original. Fine detail comes back a little softer, and small things that nobody named can come or go.
- It asks for your rights when someone becomes another person. It makes nobody into a certain person, takes no watermark off and undresses nobody.
- A long video is finished beside the call, so a call that may not wait can be repeated without losing the work.

### Changed

- The price of a transcript was read again on 25 December 2026. It is the same.

## [0.11.0] - 2026-12-25

The second command for one job: `openclips add-captions-to-video` writes what is said onto a finished video.

### Added

- `openclips add-captions-to-video --input clip.mp4 --names "OpenClips"` gives the same video back with its words drawn on it as they are said, and an SRT file beside it. Only the sound leaves your computer, and only after your yes. The picture keeps its size and its frames, and the sound is the original's own.
- Every correction is free: a name with `--names`, any other word, number or line break in the SRT file with `--words`, and another `--style` or `--place`. The transcript is bought once.
- The answer names what a person should look at: every number with its second, a time that can be a price, a name that may have been misheard, a face that a caption stands on.
- What it cannot do, said beside the price: a name, a number or a comma can be wrong, so read the captions once. In a shot with a face from the side or under a hat, look whether words stand on it.
- A skill of the same name, for agents with a shell and for agents on the hosted server.
- An Agent Tool can have several paid steps under one yes, up to the price that was shown. No released tool uses that yet.

### Changed

- More plain refusals count as a no to a paid request, such as "nope, too expensive", "No. Not this one" and "never mind".
- The skill of `upscale-image` says that a preview in the chat can lie on its side while the file is upright, so nobody pays a second time for that.

### Fixed

- A result is written beside a file with a very long name too.

## [0.10.0] - 2026-12-25

OpenClips gets its first command for one job: `openclips upscale-image` makes a small picture larger, up to 4K, with no Account, no Board and no plan.

### Added

- `openclips upscale-image --input photo.jpg --size 4k` gives the same picture back larger and clearer, beside the original. The first call shows the price and pays nothing, and no file leaves your computer before your yes. The same call again finds what you paid for and costs nothing. It takes JPEG, PNG, WebP and HEIC. A clip, a picture that is large enough already and one with transparent parts are refused before a price.
- What it cannot do, said beside the price: print that cannot be read stays unreadable, very fine lines such as a small seconds dial and the grain of leather can come out changed, and in a face you compare hair and eyes with the original.
- A skill of the same name, for agents with a shell and for agents on the hosted server.
- An **Agent Tool** is a new word in this repository: one named thing done to a file that you already have. Each is one data file in `packs/agent-tools/`. They run from the command line only, so the nine MCP tools stay as they are. `context` names them under `capabilities.agent_tools`. [ADR-0017](docs/adr/0017-agent-tools-run-from-the-command-line.md) says why.

### Changed

- "Not now", "not yet" and an unfilled place for your words no longer count as a yes to a paid request.

## [0.9.1] - 2026-12-24

OpenClips takes photos and recordings straight from an iPhone, and never sends the place where they were made.

**Update if you send your own photos or recordings to a paid model.** Up to 0.9.0 a photo inside the model's limits left as the original file, and a phone writes the place into it.

### Fixed

- No file of yours leaves with the place, the time or the phone it was made with. That holds for photos, clips and sound, on every provider, in a cloud render and in a `scout` review. The picture and the sound stay as they are, and the **Estimate** says so for each photo. A clip or a voice memo leaves under a plain name, since a phone may name it after your street. Your own file is not changed. A file that cannot be cleaned on your machine is not sent.
- A transcript gets the sound of a recording, and no longer the whole video.
- A HEIC photo works. The plan and the **Cast** go on with a JPEG copy in the colours of the web, and `plan check` names it. It used to be taken at first and refused later.
- A JPEG that an iPhone made for an HDR screen no longer stops a video render on ffmpeg 9.
- A photo in the wide colours of an iPhone keeps its skin tone when it is cropped, or made smaller for a model.
- Captions stay off the mouth in a selfie. When the face is large and low and the captions stand under it, the picture of your recording moves up, and `render` says by how much. `render verify` fails a film whose captions lie on your mouth. It used to say `ready`. The next `render` makes a film of your own recording again.
- The first caption is no longer late when the transcript starts the first word in the silence before it.
- Two captions no longer show at once after `tight_cut`, and a caption that moves off a cut keeps its words at the seconds in which they are said.

## [0.9.0] - 2026-12-24

OpenClips edits a video that you filmed yourself: it cuts the pauses and the repeated lines out of picture and sound together, and shows you a storyboard before the film is made.

### Added

- A storyboard before the film. `render` with `action: snapshot` and `inspect: {"storyboard": true}` makes one page with a row for each spoken line: its still, the words on the screen, the sounds, and the other takes of a line that you said more than once. Write a note on a row and copy the notes to your agent. The next storyboard marks the rows that changed. A row gives its seconds in the plan (`edit_s`) next to those in the film, so a note lands on the right line after `tight_cut`. It shows up to 200 rows and says when there are more. It costs nothing and needs no key.

### Fixed

- A recording that you filmed is cut in picture and sound together. `tight_cut` used to take the pauses out of the sound only, so the lips parted from the words, and with `edit.presenter.source` it did nothing. `render verify` said `ready` for both.
- A tall film shows the person of `edit.presenter.source`. It used to show the captions on an empty ground. Cutaways lie over the recording, and it steps aside for a beat that takes the stage.
- The sound of your recording is the voice of the film when no other voice is named. The film used to be silent.
- `render verify` tells you when your eyes sit high or low in a recording of yours, and no longer fails the film for it.
- A line that you said several times stays once. `render` lists its takes with their words, and `edit.audio.keep_takes` keeps another than the last, or several. Lines that are only alike ("You do not need a gym. You do not need a coach."), a short line said twice for effect and a line that comes back later all stay: `tight_cut` used to keep the last one only. A voice that a job made says every line once, so nothing in it counts as a second take.
- Captions stand below the chin while a person fills a tall frame, and on the seam while the frame is split. One split anywhere used to put every caption of the film on the seam, across the face.
- A plan may hold a recording and nothing else (`items: []`). A recording that is not in the Workspace is refused with the plan.
- In an episode on one recording, each chapter goes on where the one before ended. Each used to start the recording again. `edit.trims` and `tight_cut` now cut it there too.
- A `snapshot` and a preview show the film after its cuts, at the seconds that the finished film has. They used to show it before them.
- `edit.trims` may take the parts of a recording in any order, and clips of different sizes. The captions used to collapse, and the cut to fail.
- Many cuts of a clip at 29.97 fps no longer add up to a drift, and the clip is read once and not once for each cut.
- An HDR recording, which an iPhone makes unless told not to, keeps its colour and gets its captions. It is turned into SDR when it is cut. The film used to be dull and without captions, and `render verify` said `ready`.
- A wide recording in a tall film, in the split band or in the card is cropped around the face. The crop used to take the middle, and with it half the face. In a 16:9 film a wide recording fills the frame while nothing stands beside it. `framing.focus: [x, y]`, from 0 to 1, sets the middle of a crop by hand.
- `tight_cut` keeps a quiet word at the end of a line, and a word that the transcript gives too little time. It finds a repeated line also when you broke it off, said "sorry, once more" in between, or the transcript spells a word another way.
- Speech of 0.8 seconds or more that the transcript does not have stays in the film, when it is about as loud as the rest. `render` and the storyboard say where it is. It used to be cut without a word.
- `render` says why `tight_cut` took nothing out: the recording has no sound, no transcript, or no pause.
- A recording that `edit.trims` cuts inside a line keeps the captions of all its words.
- A 4K recording is made no larger than the film needs when it is cut. One took 7 GB of memory before, and takes 2 to 4 GB now.
- `edit.words` that is no list, and a range of `edit.trims` past the end of the recording, are refused with the plan.
- A dim recording of yours is no longer called an empty stage while your face is in it.

## [0.8.0] - 2026-12-23

OpenClips tells you the live price before you say yes and names the workspace that pays, sets captions that a phone shows, and puts the finished film in your Library.

The price you say yes to is now the service's own price of that very request, wherever it can be known before your files leave. Until now it came from a list in the package, and on 2026-12-23 that list was wrong for 6 of the 14 models we could compare.

**Update every client that shares a Workspace.** OpenClips 0.7.1 and older cannot open a **Run** that this version has saved, or a **Board** on which it has drawn.

### Changed

- With an API key, an **Estimate** reads the live price of each exact request before it asks for your yes, and the question says `live price`. Asking is free. It sends the words of the request and no file, and the question says so. A large plan asks for six prices at a time and for 15 seconds at most. When the service is slow, a live price that it gave in the last 10 minutes for the same question stays, so a large plan can still be paid.
- When the live price cannot be read, the **Estimate** calls the price a snapshot, gives its date and says why. A yes to a live price does not pay a snapshot, and neither does `auto_approve_under` or an earlier `approve.ceiling_usd`: OpenClips asks you again.
- The price is read once more just before a job is sent, this time with its files. If it is not the price that you approved, nothing is made, nothing is spent and the new price is shown. For a **Presenter Take**, a transcript, a clip with a reference video and a GPT Image request with pictures the first price is worked out from dated rates, because the service prices them by files that do not leave before your yes. There only a higher price stops the job.
- The training of an avatar shows the live price too, reads it once more with the photos, and stops before the character is made when it moved. It used to show a fixed ⚡25.
- Without a key nothing opens the network, and the price is called a snapshot with its date.
- Each question about money says which balance pays: an API key spends top-up credits only, while plan credits and the ⚡30 from signup work through `https://mcp.openclips.ai`. Dollar figures are labelled as the price without a plan, at $0.0125 a credit.
- `estimate.rows` carry `credits`, and `basis` is `live` for a live price. `estimate.note` says in words how the prices are known and which balance pays.
- The registry entry `io.github.openclips/skills` describes the local 9-tool server alone. The hosted server has other tools and its own entry, `io.github.openclips/mcp`.

### Fixed

- Snapshot prices of six models are current again: Wan 2.7 Image Pro ⚡16, Qwen Image 3.0 Pro ⚡18, Nano Banana 2.1 and Nano Banana Pro ⚡11 at 2K, Kling 3.0 ⚡102 for 5 seconds at 1080p, MiniMax H3 ⚡97 for 10 seconds at 768P.
- Kling 3.0 clips with `audio_mode` set go out. The service takes `native` or `off` there, and OpenClips sent `true` or `false`, which was refused at no cost.
- Wan 2.7 Image Pro and Qwen Image 3.0 Pro get their size as `2048*2048`. The service refuses `2048x2048` for these two.
- A job with no count of its own from the service is recorded at the live price that you approved.
- With several workspaces, the one that holds credits which your key can spend pays. OpenClips used to prefer a workspace with a linked Meta account, also when it was empty. The question before money names the workspace, and the others that can pay too. A job pays from the workspace of its yes and never picks again, and a yes does not cover another workspace.
- Paid jobs read the `.env` of your project. They ran in a folder of their own and missed it, so `OPENCLIPS_WORKSPACE_ID` counted for the balance and not for the order.
- A refusal that waits for a first payment (`plan_feature_required`) names the workspace that was asked, what your key can spend there, and your other workspaces.
- Captions of a generated voice show the words of its script, and the transcript only says when. A Montenegrin `cijelom` used to come back as `celom`, and two such words in a row dropped the spelling of the whole line. Words that somebody says on camera stay as they were heard, in the dialect of the script.
- A tall film in bare pixels (`720x1280`) keeps its hook and captions in the part of the frame that Instagram, TikTok and YouTube all leave free. They used to stand under the interface of the app.
- Captions with no marked keyword are set in upright Inter in **Styles** whose display face is an italic (`product-commercial`, `cinematic-showcase`). Whole lines used to be thin italics. A caption at the top moves down while a hook stands there.
- `cast` (`action: list`) shows the products of your workspace, and `payload.search` finds one by name. A section that does not answer leaves the others in the answer.
- `account` (`action: scout`, `sub_action: review`) finds a film by the path that `render` gives.
- A film whose sound is fully silent renders. It used to stop with an ffmpeg error.
- A shot that an edit slows down is named with the length that is seen. A warning used to read "holds for 3.0 s (> 4.5 s)".

### Added

- The finished film is saved to the Library (under Uploads) of the workspace that paid for work in its **Run**, one version for each cut, and the question before the money says so. An **Account** can say no once (`payload: {save_to_library: false}`). A film whose **Run** paid for nothing stays on your computer until you ask for `render` (`action: save`). The cut before a new one stays in `out/history/`.
- `plan` (`action: check`, `dry_run: true`) shows the price while a **Style** still waits for its approval, so you can decide on both at once. A waiting **Style** and the faults of a **Plan** are said together.
- `plan` (`action: check`) warns before money when a film is cut much slower than the **Reference** that its **Board** was measured on (`reference_pace_mismatch`), and when spoken takes share no picture of the room (`takes_share_no_setting`).
- `plan` (`action: route`) prices footage with no presenter (`mode: footage`) beside the presenters, and first for an **Account** whose films show no host.
- `style` (`action: learn`) writes the **Board**'s page at once when the **Style** waits for you, and names the word limits before you write.
- `render` (`action: verify`) warns about captions outside of the safe box or with too little contrast to the picture behind them, and about the height of the eyes when somebody speaks in a filmed clip. It also asks what only a look can answer: is the room the same between the takes, is each label spelled right, does anything move by itself.

## [0.7.1] - 2026-12-22

OpenClips asks for money once and keeps to it: your ceiling now covers your picks and your edits, a clip that is already paid is never offered for sale again, and the first price of a caption transcript holds. The numbers in brackets are issues on github.com/openclips/skills.

### Fixed

- Voices are made again when the API renames the language field of a voice model. OpenClips tries the field's other name, then leaves it out. The API refuses an unknown name before it charges, so nothing is paid twice (#16).
- A moodboard photo no longer lends its person, hands or room to a clip. The prompt of a clip takes only framing, light and colour from the photos of its style, and says that every person on screen is one of its **Cast** or one that the shots describe (#17).
- `points` on the closing card are drawn in `mode: "sheet"`, as `bullets` are, up to three. For every other closing, `plan` (`action: check`) names each line that will not be drawn (`end_card_lines_left_out`), so a price or an offer no longer goes missing without a word (#18).
- The first **Estimate** of a caption transcript covers the length that the clip or voice comes back with. A 10 second clip arrives as 10.04 seconds, which used to cost one credit more after the yes (#19).
- A clip, voice or sound that is finished and paid, and whose link comes a moment later, is fetched. It used to be marked as failed, and the next step offered to pay for it again. When no link comes for ten minutes, OpenClips keeps the task's id and looks at the same task again at no cost.

### Changed

- A yes with `approve.ceiling_usd` also covers later picks and edits of the **Plan** in the same **Run**. It holds while the total stays under the ceiling, the style is the same, no other provider is paid and no new or replaced file leaves your computer. When one of these changes, or a job under that yes was refused, failed or lost its answer, OpenClips asks again and says why. The question before a yes names what goes out later under the ceiling, and a new ceiling replaces the old one, also when it is lower. The **Run** keeps the list of estimates that each yes paid for (#21).
- The `ugc-handheld-phone` script profile no longer asks a generated presenter to speak as a customer. For supplements, health and beauty products, `plan` (`action: check`) names each line that claims personal use or results (`made_up_testimony`), in English and in Bosnian, Croatian, Montenegrin and Serbian. A real customer's own words, with their yes, go in `brief.real_testimonial` (#20).

## [0.7.0] - 2026-12-22

The films OpenClips draws on your own computer move and sound better: fast moves blur as on a camera, sounds land on their picture, and one shot can grow into the next.

### Added

- An effect lands on its picture: `hit_at` (or `hit_moment` for a spoken word) takes the second of the contact, and the sound starts early by its own lead-in. Every **Kit** sound knows where it hits (`hit_s` in `kit/sounds/CATALOG.json`: 0.17 s into `data-pop-1`, 1.14 s into `riser`), and a sound of your own is measured. `at` still starts the file there, so no existing plan moves.
- `edit.motion_blur: true` draws a finished film with a camera's open shutter. Fast moves in HTML, SVG, canvas and Three.js scenes streak along their path instead of jumping. A stretch that moves too fast to blend is drawn once more with up to 8 times as many pictures, so it shows a smooth streak and no row of copies. Captions, the closing frame, **Kit** widgets, footage and anything marked `data-motion-blur="off"` stay sharp, cuts stay clean, and previews stay quick.
- `taste_read_time`: `plan` (`action: check`) and `render` (`action: verify`) warn when a beat, the end card, or a caption of a film with no voice leaves before a viewer can read it once, and say how long to hold it or how many characters fit.
- `render` (`action: verify`) asks a person to look at a stretch of 3 s or more that moves far less than the rest of the film.
- `edit.joins` draws a **Join** from the **Kit** over a cut, between drawn scenes, footage or one of each: `carry` (a block that both shots share grows over the frame and settles in the next shot), `page` (a sheet slides across) and `aperture` (the picture closes on one point and opens from another). Each is a small file in `kit/video/joins/`, so a new one needs no engine code.
- `launch-film`, the 24th **Style Pack**: a 12 to 45 second launch film around one object that lives from the first frame to the last. Its **Playbook** settles the sentence, the object, the music and the hardest second before anything is drawn.
- `tools/film_bench.py` compares finished films of the same brief blind. It strips names and metadata, shows half of the judges each pair the other way round, and prints the votes with the odds of chance beside them. It calls no model.

### Fixed

- A drawn scene with many `to` or `from` moves renders. Each one used to double the work of the next, so a scene with about thirty never finished a picture and ran into the render's time limit.
- The camera of `kit/camera_rig.js` stands still between two equal keyframes. It used to drift away and back while it held, and shrank the picture to 73% before a dive.
- Thin light lines that move fast over a dark ground keep their smooth streak under `edit.motion_blur`. The check on the second drawing used to take them for another picture, and the row of copies came back.
- `render` (`action: snapshot`) shows the error of a scene whose script failed on the frame itself. It used to return a blank frame and `ok`.
- A chapter of an episode finds the moments and selections of the one voice that runs over the whole episode (`at_moment`, `during_selection`), counted from its own start. They used to be ignored there. A moment that is spoken in an earlier chapter is refused by name.
- A **Style Pack** made for wide and for tall films no longer warns about an aspect mismatch when a plan uses the other of its two shapes.

### Changed

- The nine **Style Packs** whose scenes are drawn in code each say when to turn on `edit.motion_blur`, which sounds to land with `hit_at`, and where a **Join** fits or does not. Every rule was tried on a film made with and without it.
- `plan guide` and `kit/video/README.md` name `edit.audio.music_file` and `mix_file`, and hold a whole scene to start from.

## [0.6.2] - 2026-12-22

### Changed

- Every link to the OpenClips site, in the docs, the installer and the plugin manifests, goes straight to its page: no trailing slash, and no redirect because of it.

## [0.6.1] - 2026-12-21

### Added

- `account` (`action: wallet`) reads which workspace the key is used with and what the key can spend there (`wallet.api_spendable`). `context` says how to check and opens no network itself. Set `OPENCLIPS_WORKSPACE_ID` to choose the workspace that is charged.
- `openclips-seedance-2.6` (Seedance 2.6: 4–30 s at 720p, 1080p or 4K, reference pictures, a reference clip, reference audio, opening and ending frames). A reference clip is priced by the service's own formula.
- The `openclips` command: `openclips <tool> --json '{...}'` runs any of the nine tools from a shell, in the default Workspace. Every skill now says how to reach the tools from any agent: the tools by name, else the command, else the hosted connector at `https://mcp.openclips.ai`.
- Taste warnings at plan check and on every render: a scene drawn from shapes with no real picture, glass and glow type, a button that is only an instruction, too many text elements, a film that switches between footage and drawings, and placeholder art (`product-stage`). A **Board** whose production grammar is drawn in code on purpose is not warned.
- A voice, video or presenter item takes `dialect`; an empty string turns the **Account**'s dialect off.
- `adapters/cloud_renderer.py` speaks the live render service (`media/renders/`): a free lint, a free price, and a paid render that needs the approved price. No tool calls it yet.

### Changed

- `openclips-omni-flash` is Gemini Omni 1.2 Flash on the model registry: 3–15 s, 720p unless asked, 3 / 9 / 13 / 26 credits per second (was a retired model id that the service refused).
- No workflow needs a second key. `style` (`action: learn`) with no `style_parts` and no reading-model key now answers with the **Reference** files to look at and the call to make. `render` (`action: verify`, `critic: true`) on a static gives the calling agent the files and the checklist (`host_review`).
- The hosted connect address is `https://mcp.openclips.ai` everywhere. Skills no longer point an agent at a remote setup prompt or tell it to run install commands, and no longer promise free credits for an API key.
- Voice, music and effects use only the registry route. A request that an older version stored for a retired audio route is refused with the way on; a job that was already accepted is still fetched.

### Fixed

- An **Account**'s dialect no longer rides on another language: an English or Spanish line of a Montenegrin **Account** names no dialect, in on-camera speech, voiceover, post copy, static copy and their checks.
- A voiceover in Montenegrin (`cnr`) or `bhs` is read by the Serbian voice instead of being refused; a language that the voice model does not list is left out of the request.
- A voice named by its OpenClips id (`288`) is sent as the voice's own id, a cloned voice is marked as a clone, and a delivery note in free words (`enthusiastic`, `calm`) sets the tone again. The dialect is no longer written into the delivery note.
- `cast` (`action: list`) no longer breaks on a **Board** that has a **Reference**, and a remote Library that does not answer leaves the local **Cast** in the answer with a warning.
- A payment that is refused for credits says why: an API key spends top-up credits only, and the hosted connector also spends plan and bonus credits.
- With several workspaces, the one with API access and credits is used, the same one every time, instead of the first in the list.
- A video plan with nothing to make is told the exact shape of a `$0.00` local film, and a visual that names missing footage is refused with the plan instead of at build time.
- Music and effect lengths are whole seconds inside the model's span, music `energy` and `sections` reach the prompt, and blank text is refused before any paid call.
- A reference clip on a registry model is sent in the field that the route reads, and the live waiting states of a job no longer read as unknown.

## [0.6.0] - 2026-12-21

### Breaking change for BYOK users

- Media generation defaults to OpenClips with `OPENCLIPS_API_KEY`. A direct provider key alone no longer selects a model or switches billing accounts when the OpenClips key is missing. For a direct BYOK adapter, explicitly set the item's `model` or the corresponding entry in the plan's `models` map. For example, set `"models": {"voice": "eleven-v4"}` to use your own ElevenLabs account for voice. Review the provider and outgoing files in a fresh **Estimate** before approval. Local planning and editing still work without keys.

### Added

- Use `plan route` to choose local Kit editing or compare video options before creating a **Run**. Presenter options include Muse Video 2, Avatar 6 and Avatar 6 Turbo. Compare HappyWan and Kling 4.0 for individual animated shots.
- Five new **Style Packs** bring the Catalog to 23. Use `prompts-kit` for seven paired demonstrations, `two-frame-reveal` for a decisive transformation, `one-photo-worlds` for a matched before and after, `one-scene-nine-styles` to compare animation techniques and `ink-and-impact` for wordless action. Each starts with its own palette and accepts the Account’s material.
- The installer can verify a nine-second local video with `--demo`. The Kit examples also demonstrate matched transitions and editable offers at 30 or 60 fps.

### Changed

- The development packs `prompts-looks` and `prompts-products` are now photo and product applications of `prompts-kit`. Existing forked **Boards** keep their local copies. Use `prompts-kit` for new forks.
- `openclips-avatar-6` costs 21 credits/s at 1080p and 30 credits/s at 2K. Each **Presenter Take** accepts 2–120 s of audio. Split longer episodes at sentence boundaries and bind each chapter’s take. The measured recording sets the duration for a supplied `audio_source`.
- Removed `openclips-kling-4.5-preview` after five failed generation attempts. `openclips-happywan-prime` requires an explicit request and returns an `untested_generation` warning. Only its cost preview has been verified.

### Fixed

- The standalone wheel includes the Three.js floor plan renderer and bundles `yt-dlp` for public Reference URL downloads (`account scout`). The local capability check verifies Three.js launcher/viewer modules and resolves `yt-dlp` inside active virtualenvs with `--ffmpeg-location`.
- Consecutive portrait widgets share motion across cuts while gaps, overlays and separately layered shots keep their own timing. Verification flags long holds and stray frames for inspection.
- Single-take Reference videos omit empty `manner_patch` in `deconstruct` handoffs, update starter Board titles on `style learn`, align telemetry `aspect` (`4:3`, `4:5`, `3:4`) and `caption_band` filtering with `reference_blueprint`, validate local Kit `widget_vars` in `plan route`, and show a passing local `items: []` example plan on `code_animation` Boards.
- `install.sh` resolves custom `XDG_BIN_HOME`/`XDG_DATA_HOME` paths after auto-installing `uv` and waits for async first-time HyperFrames browser downloads during `--demo`.

## [0.5.8] - 2026-12-17

### Added

- **Viral Clone & Reusable Style Board (`openclips-viral-clone` skill, `core/seam_gate.py`, `core/variants.py`, `adapters/video_measure.py`, `adapters/motion_prep.py`):** Added end-to-end viral reference deconstruction, CV + Audio DNA telemetry, slot-swap cloning into reusable isolated **Board**s, motion-guided shot re-shoots with zero-identity-cloning guardrails, deterministic `$0` seam linting, batch viral hook/language variants (`plan` `action: variants` with `$0` `reuse_from`), and 8 new interactive HyperFrames motion widgets (`kit/video/widgets/`).
- **`$0.00` Local Spectral Audio DNA (OpenClips Single-Key `OPENCLIPS_API_KEY` UX):** Replaced third-party stem-separation key requirements in Video Lab `deep_audio` with an offline FFmpeg + numpy spectral analyzer measuring BPM, vocal register, SFX transient counts, voice-to-BGM ratio, and archetype at `$0.00` with zero extra vendor keys.
- **`dark-narrative` Style Pack (18 Style Packs total):** Added a dedicated low-key 16:9 / 9:16 documentary & suspense Style Pack (`packs/styles/dark-narrative/`) with motivated practical lighting, scene-controlled camera direction, and `native_audio: preserve`.
- **Pre-assembly `$0` 4-fps Vision QA, `dry_run` Plan Check & `inspect.step_s`:** Auto-emits `$0` 4-fps contact sheets and unexpected mid-clip cut warnings on completed video clips, supports `plan` (`action: check`, `dry_run: true`) without minting orphan Runs, supports `inspect.step_s` in `render snapshot`, auto-records `manifest.json` on `job wait` (exposing sanitized `creative_id` / `handle_meta`), and adds `capabilities` + `yt_dlp` status to `context`.

### Fixed

- **P0 HyperFrames font lint regression & non-looping render recovery:** Aligned emitted CSS font stacks strictly to declared `@font-face` families, scanned widget and kinetic/depth end-card fonts, eliminated the `.cap.bare::before` `negative_z_index` warning, and persisted deterministic render failures with `plan_digest` so `next` stops looping on unchanged broken plans.
- **P0 Spending Scope & Video Lab Governance:** Enforced strictly offline `$0` `telemetry_only: true` reviews (0 outbound ASR/audio calls, `MEASURED_ONLY` verdict, explicit `checked`/`not_checked` coverage, `>120s` truncation disclosure, `-1.0 dBTP` clipping & flash detection, and `< 8.0` `SHIP` block); stopped implicit Wave-1 approvals from expanding ceilings to full plans or paid Critics without explicit `approve.ceiling_usd`; rejected negative `approve.said` strings; added pre-approval credential/`yt-dlp` checks, idempotent Video Lab receipts, spend ledger tracking in `context.money`, and transcript `preview_cost` routing; isolated optional `music` jobs so music failures never block video takes.
- **P1 Prompt Precedence, Native Audio, Cast, Verdict & URL Ingest:** Added `to_camera: false` and diegetic ambience support for in-scene dialogue; gave explicit shot `camera`/`lighting` precedence over conflicting Board daylight/locked-camera prose; warned when native-audio clips assemble on `native_audio: mute` Boards; enabled clip-level `verdict` after draft renders exist; added `cast register` auto-inference from local `asset` ids (including exact brand/logo assets); refused empty 0-fact `ingest_url` fetches without caching.

### Changed

- **Complete 5-Skill, Start Guide & Agent Setup Overhaul:** Rewrote `agent-setup/prompt.md`, `packs/guides/start.md` (`< 4,096` chars), and all five plugin skills (`openclips`, `openclips-setup`, `openclips-video-review`, `openclips-verdict`, `openclips-viral-clone`) around effortless single-key (`OPENCLIPS_API_KEY`) onboarding, EN+BHS natural-language triggers, honest `720p`/`1080p` vs `480p` resolution guidance (removing stale in-place promotion promises across all formats, guides, and Style Pack playbooks), transparent spend approval cards, and mandatory `$0` 4-fps visual QA.

## [0.5.7] - 2026-12-14

### Added

- **Unified OpenClips Video Lab — Full-Video Review & Viral Deconstructor (`adapters/video_lab.py`, `tools/video_lab.py`, `openclips-video-review` skill):** Added two-layer video intelligence (Layer-1 `$0` deterministic FFprobe/FFmpeg/OpenCV/ASR telemetry + optional Seed Audio 1.5 3-stem Audio DNA; Layer-2 native audiovisual `gemini-4-argon` `thinking="medium"` analysis) covering the full video timeline from `0.0s` to the final frame.
- **MCP `account` `scout` actions (`deconstruct` & `review`) with zero schema growth:** Exposed `account` (`action: scout`, `sub_action: deconstruct | review`) under the existing 9-tool `< 10 KB` contract with Money Gate cost disclosure, `$0` `telemetry_only: true` offline mode, optional side-by-side viral reference comparison, prioritized `P0/P1/P2` Creator Fix Sheets, counterfactual `DRIVER/SUPPORTING/INCIDENTAL/CONFOUND` virality teardowns, and automatic `reference_blueprint.json` export onto any Board.
- **Public `openclips-video-review` workflow skill:** Added the fourth plugin workflow skill (`plugins/openclips/skills/openclips-video-review/SKILL.md`) for Claude Code, Codex CLI, Grok Build, and Antigravity.

### Changed

- **Upgraded Pre-Verdict Critic defaults (`adapters/critic.py`):** Raised multimodal critic calls to `thinking="medium"` and `max_tokens=8192` with optional Layer-1 deterministic telemetry injection so mid/late-video craft defects and audio pacing gaps are caught reliably.

## [0.5.6] - 2026-12-14

### Changed

- **Single-key public MCP configuration (`OPENCLIPS_API_KEY` only):** Simplified public MCP registry manifests (`server.json`, `smithery.yaml`), `.env.example`, `README.md`, and `docs/models.md` to expose only `OPENCLIPS_API_KEY` for unified OpenClips Credits routing, removing third-party BYOK provider keys and redundant internal environment variables from public directory schemas.
- **MCP directory metadata (`glama.json` & badge):** Added root `glama.json` maintainer manifest and Glama MCP directory links in `README.md`.

## [0.5.5] - 2026-12-14

### Fixed

- **Shared HyperFrames cache & dramatic local disk reduction:** Replaced per-run `.hyperframes-cache` directories (each duplicating the `~170+ MB` `chrome-headless-shell` runtime) with a single shared private (`0700`) cache at `${XDG_CACHE_HOME:-~/.cache}/hyperframes` (with automatic fallbacks to `~/.local/share/openclips/hyperframes-cache`, per-user tempdir, or sandbox `work_dir/.hyperframes-cache`) and capped extract caches via `HYPERFRAMES_EXTRACT_CACHE_MAX_MB=512`.
- **Zero-copy media staging & automatic render scratch cleanup:** Hardlink staged media into render workspaces (`os.link` with `shutil.copy2` fallback), prune intermediate HyperFrames project histories (`~/.hyperframes/projects/.../history`), and automatically clean up disposable render scratch (`comp/`, `scenes/`, `picture.mp4`, `build-<id>/`, `work_dir/audio`, `snapshot-work-*`, `preview-work-*`, `preview-prep-*`, `critic-*`, episode `part-*` dirs, and orphaned `.mix-*` temp directories).
- **Automatic legacy cache cleanup & `doctor --clean`:** `run-mcp.sh` now strips legacy `.hyperframes-cache` directories before workspace migration and runs a daily detached background sweep for pre-v0.5.5 per-run caches; added `python -m tools.doctor --clean [--dry-run]` and `python -m adapters.renderer --clean-cache` for on-demand cleanup.

### Changed

- **Updated OpenClips.ai product overview in skills:** Added canonical OpenClips.ai platform highlights (built by Coinis, Marketing Studio, 107 video & image models from one credit wallet, transparent pre-render credit pricing with failed-render refunds, OpenClips MCP, Team/Enterprise pooled credits/spend caps/SAML SSO/C2PA provenance, and free starter credits with no card required) across `openclips`, `openclips-setup`, and `openclips-verdict` skills.

## [0.5.4] - 2026-12-11

### Added

- **Cloudflare-style one-line agent onboarding (`agent-setup/prompt.md`):** Added a canonical agent setup guide (`Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md`) using native first-party plugin commands per agent (avoiding `curl | bash` blocks in Claude Code Auto Mode + Sandbox), automatic legacy `openclips-director` cleanup, in-chat `/plugin` fallback instructions, and a clean final API key step with clickable `https://openclips.ai/settings/api` right above `/plugin configure openclips@openclips`.
- **Automatic local `ffmpeg` & `ffprobe` provisioning:** When `ffmpeg` or `ffprobe` is missing on `PATH`, OpenClips now automatically installs SHA-256-verified static native binaries (`darwin-arm64`, `darwin-x64`, `linux-arm64`, `linux-x64`, `win32-x64`) into `~/.local/share/openclips/bin` via `python -m adapters.audio --ensure-ffmpeg` (background-bootstrapped by `run-mcp.sh` and synced in `install.sh` / `make setup`) with zero Homebrew or `sudo` needed, and surfaces them automatically to Python adapters and HyperFrames (`HYPERFRAMES_FFMPEG_PATH` / `HYPERFRAMES_FFPROBE_PATH`).

### Changed

- **Cleaner Claude Code `userConfig` prompt & interactive TTY key entry:** Updated `plugins/openclips/.claude-plugin/plugin.json` so `https://openclips.ai/settings/api` appears directly above the masked Keychain input box in `/plugin configure openclips@openclips`, and added an optional masked interactive API key prompt + legacy `openclips-director` cleanup to `install.sh`.

## [0.5.3] - 2026-12-10

### Added

- **One-command public installer (`install.sh`):** Bootstraps `uv` when missing, pre-warms the shared OpenClips (`openclips-core`) runtime and `hyperframes@0.9.75` (`<1 s` first MCP connect), registers the plugin for both **Claude Code** and **OpenAI Codex CLI** automatically (`--client auto|claude|codex|all|none`), checks `ffmpeg`/`ffprobe` and Node.js 22+, and optionally configures `OPENCLIPS_API_KEY`.
- **Full environment readiness in `context`:** `context` now reports `workspace_path`, live `.env` `env_paths` (paths only, never secrets), and `media_tools` (`ffmpeg`/`ffprobe` availability + OS install fix), and marks optional fallback renderers clearly.
- **Self-healing workflow skills & plugin icon:** Added `oc-mcp` preflight/troubleshooting guidance to `openclips` and `openclips-setup` skills plus a bundled 512×512 plugin icon (`.claude-plugin/icon.png`) for zero-warning `claude plugin validate`.

### Fixed

- **Workspace survives `claude plugin uninstall`:** Moved the default persistent **Workspace** out of ephemeral plugin data into `~/.local/share/openclips/workspace` (and automatically migrates existing v0.5.0–v0.5.2 plugin-data workspaces on first launch) so uninstalling/reinstalling the plugin never wipes Accounts, Boards, Cast, Memory, or Runs.
- **Project-folder `.env` discovery & optional `OPENCLIPS_API_BASE`:** `adapters/env.py` now reads `$PWD/.env` and `~/.local/share/openclips/.env` live; `openclips_api` defaults `OPENCLIPS_API_BASE` to `https://api.openclips.ai` so setting `OPENCLIPS_API_KEY` alone works across plugins, CLI, `uvx`, `make doctor`, and Claude Desktop.
- **Bulletproof MCP launcher (`run-mcp.sh`):** Augments minimal macOS/Linux GUI `PATH`s (`/opt/homebrew/bin`, `~/.local/bin`, Node managers), uses PID-aware stale lock cleanup (eliminating 120 s deadlock after hard kills), removes slow `pip --upgrade pip` during the 30 s MCP handshake, reuses pre-warmed shared venvs, pins git fallback to `@v<version>`, supports Windows Git Bash venv paths, and logs startup/HyperFrames diagnostics to `mcp-startup.log` and `hyperframes-warmup.log`.
- **Zero-argument `openclips-mcp` & cleaner Claude `userConfig`:** `core.mcp` defaults to `~/.local/share/openclips/workspace` when `--workspace`/`OPENCLIPS_WORKSPACE` are omitted, removed unnecessary `openclips_api_base` prompt from Claude `userConfig`, aligned Node.js 22+ requirements across docs/Makefile, and added copy-paste `claude_desktop_config.json`.

## [0.5.2] - 2026-12-10

### Added

- **Single-key OpenClips audio routing:** Added OpenClips API voiceover, music, SFX, and transcript models (`openclips-voice`, `openclips-music`, `openclips-sfx`, `openclips-scribe`) with key-aware default routing so `OPENCLIPS_API_KEY` alone handles image, video, voice, music, SFX, and transcription without requiring `ELEVENLABS_API_KEY`.
- **Pre-approval provider & engine readiness checks:** `context` now exposes ready/missing `providers` and render `engines`; `plan check`, `cast draw`, and `style learn` refuse missing provider keys or render engines before asking for spend approval.
- **Zero-friction setup & `make doctor`:** Added `tools/doctor.py` (`make doctor`), root `.mcp.json`, multi-version Python `>= 3.12` detection (`3.14`/`3.13`/`3.12`/uv), automatic HyperFrames `0.9.75` pre-caching in `make setup` and `run-mcp.sh`, and fast PyPI wheel installs with GitHub fallback.
- **Partial-key regression suite:** Added `only_keys` test fixture and 20 regression tests (`tests/test_provider_key_routing.py`) covering partial-key routing, live `.env` reload, multi-wave approval carry-forward, caption cut clearance, loudness convergence, font subsetting, and packaging.

### Fixed

- **Live `.env` reload:** Editing `.env` now reloads credentials dynamically without restarting or reconnecting `/mcp`.
- **Spend accounting & Money Gate UX:** Prevented completed paid OpenClips jobs from recording `$0.00` unless explicitly marked as free grants, carried unchanged-plan wave approvals across post-voice digest shifts without asking for a second yes, and standardized all user-facing approval costs to two decimal places (`$X.XX`).
- **Video craft & verification:** Auto-cleared captions from visual and measured shot cuts, added iterative `-14 LUFS` loudness convergence, blocked `verdict` (`status: accepted`) over failed `render verify` reports, fixed `placement: "top"` in both HyperFrames and EffectCraft, fixed engine-aware build cache matching, subsetted HyperFrames kit `@font-face` bundles to only fonts used by the timeline, eliminated false `9:16` presenter framing and unchanged-asset warnings, auto-retimed mild clip shortfalls, and added `low_resolution_upscale` warnings for `<720p` footage targeting `1080p`.
- **Short-edit defaults & `cast keep` ergonomics:** Auto-synthesized Frame-0 `top` hooks from `brief.frame0_text`, auto-attached kept logos to `end_card: {}`, allowed in-place `cast keep` rights upgrades (`reference` -> `mine`/`licensed`), and clarified `publisher` rights guidance.
- **Packaging:** Added `fonttools>=4.50` to `pyproject.toml` runtime dependencies and fixed README install commands.

## [0.5.1] - 2026-12-09

### Changed

- **100% MIT offline timeline runtime:** Replaced bundled proprietary `kit/vendor/gsap.min.js` with a first-party MIT deterministic timeline engine (`kit/vendor/timeline.js`, `window.OpenClipsTimeline`) compatible with offline HyperFrames static and video compositions, Three.js scenes, and camera rigs. Updated `THIRD_PARTY_NOTICES.md` and packaging checks accordingly.
- **README redesign & onboarding:** Added 30-second install commands for Claude Code, Codex (`skills.sh`), Grok Build, Antigravity, and `uvx`; clear free-local vs. `OPENCLIPS_API_KEY` (top-up Credits) vs. Hosted OpenClips MCP (OAuth) callouts; visual 9-pack Style Pack gallery; feature comparison table; and Style Pack contribution guide.
- **OpenClips Library Elements, Avatars & `element_refs` linking:** Added `adapters/library.py` and extended `cast` (`action: list | register | avatar_status`) plus `plan` `element_refs` (`element:<id>`, `element:<id>:look:<lookId>`, `avatar:<id>`) with `@Name` prompt linking to upload, register, and list Characters (with Money-Gate-protected OpenClips Avatar training & BytePlus `seedanceAssetUri` sync), Outfits/Looks, Locations/Scenes, Environments, Styles, and Library Reference assets.
- **Unified `OpenClips` plugin & manifest naming:** Standardized the marketplace, plugin, skill, manifests, docs, and user-agent identifiers to `openclips` / `OpenClips` (`openclips@openclips`, `plugins/openclips/`, `skills/openclips/`).
- **Cloud MCP & pricing clarity:** Clarified `plugins/openclips/README.md` to distinguish Hosted OpenClips Platform MCP (`https://openclips.ai/mcp`) from self-hosted OpenClips 9-tool Streamable HTTP deployments (`https://<your-openclips-mcp-host>/mcp`), and added a snapshot pricing/availability note to `docs/models.md`.

### Added

- **Public CI & community health:** Added `.github/workflows/ci.yml` (Python 3.12 & 3.13 matrix running `tools/validate.py` and offline `pytest`), `CODE_OF_CONDUCT.md` (Contributor Covenant v2.1), structured GitHub Issue templates (`.github/ISSUE_TEMPLATE/style-pack.yml`, `bug-report.yml`, `config.yml`), and `.github/PULL_REQUEST_TEMPLATE.md`.
- **Ecosystem discovery manifests:** Added Official MCP Registry `server.json`, `smithery.yaml`, PyPI discovery `keywords`/`classifiers`/URLs in `pyproject.toml`, and automated manifest parity tests.

## [0.5.0] - 2026-12-09

### Added

- Open-source release of **OpenClips v2** (`openclips-core`) under the MIT License.
- Unified 9-tool platform contract (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`) across CLI, local stdio MCP, Cloud Streamable HTTP MCP, and standalone Python package.
- Multi-platform plugin manifests and workflow skills (`openclips`, `openclips-setup`, `openclips-verdict`) for Claude Code, OpenAI Codex / ChatGPT Work, xAI Grok Build / Grok Bot, and Google Antigravity.
- Four-level isolation (`Workspace -> Account -> Board -> Run`), Money Gate cost/disclosure approvals (`core/jobs.py`), and bounded OpenClips Memory & Reflection (`core/memory.py`).
- Curated global **Catalog** (`packs/`) with Style Packs, Formats, platform sizes, Cast sheets, hook/script/research/performance rules, and offline eval suites.
- Brand-neutral **Renderer Kit** (`kit/`) with HyperFrames-first video/static layouts, bundled OFL-1.1 desktop fonts, normalized 48 kHz SFX library, YuNet face framing, and dual-engine 2D-to-3D floor plan rendering (Three.js r187 Studio + Blender 5.x Cycles).
- Cloud render worker and Blender render worker Dockerfiles (`deploy/`), plus full offline validation gate (`tools/validate.py`) and pytest test suite.
