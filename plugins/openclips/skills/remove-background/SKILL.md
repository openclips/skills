---
name: remove-background
description: 'Takes a photo and the name of one thing in it, and returns that thing alone as a PNG with a transparent
  background, or on white or a color you name. Use when: A product, a person or an animal has to stand alone, for
  a shop listing, an ad, a slide or a video. The thing stands on or among other things, such as a bag on a sideboard,
  and only the bag should stay. The same photo is needed on white or on a brand color. Asked for as "Cut out this
  product.", "Recorta este producto.". Not for: a new scene behind the subject; a video without its background.'
---

# Remove background

Takes a photo and the name of one thing in it, and returns that thing alone as a PNG with a transparent background, or on white or a color you name.

Not for:
- A new scene behind the subject: use an image editor, because it draws a background and this only takes one away.
- A video without its background: use a video tool, because this takes one still picture.

## Which way
- **A shell, and a key in `OPENCLIPS_API_KEY`:** use the command. A key spends top-up credits only.
- **No shell, or no key:** there is no hosted call for this tool. Tell the person so, and give them the command to run themselves. The two models give two pictures, and only the command, on the person's own computer, can lay one over the other and keep the one thing that was named.

Show the price that comes back and wait for the person's yes. A wish for the result is not that yes.

One yes covers every step, up to the sum that was shown: the picture that shows which thing is meant, the cut-out.

**Say this in the same message as the price, before the yes, and leave none of it out:** Where an opening shows partly the thing itself and partly the room, a strip of the room can stay. Look at each opening when the ground is a color. Clear glass keeps what was seen through it. A part that is hidden behind something else stays missing. When several things of the same kind stand close together, look whether the right one was kept.

## How to make it good
1. Open the photo and name what you see, not what the person calls it at home. "The black leather handbag with its handle" works better than "my bag".
2. Name every part that has to stay, such as a lid, a strap, a paper tag or a stand. What is not named can go.
3. For several things that belong together, name them all, such as "the two drinking glasses".
4. Use --shadow none for something that hangs or lies flat, such as a shirt.

## The command
```bash
openclips remove-background --input photo.jpg --subject "the black handbag with its handle"
```

This shows the price and pays nothing. No file leaves the computer. After the person's yes, run the line in `next.command`, with the person's own words in the open place at its end:

```bash
openclips remove-background --input photo.jpg --subject "the black handbag with its handle" --approve <estimate> --said "<the person's own words>"
```

When `openclips` is not found, or does not know `remove-background` because it is older, put `uvx --from 'openclips-core>=0.17.1'` before the line.

| Option | Values | What it does |
|---|---|---|
| `--input` | `jpg`, `png`, `webp`, `heic` (needed) | The photo. The subject should be whole in it. |
| `--subject` | text (needed) | The one thing that stays, named as you see it in the photo, with all that belongs to it, such as "the black handbag with its handle". Everything that is not named goes. Another subject is new work with a new price. |
| `--ground` | `transparent`, `white`, `RRGGBB` (`transparent` when left out) | What stands behind the subject. A color is six hex digits, such as E9C46A. Another ground for the same photo and subject costs nothing more. |
| `--shadow` | `soft`, `none` (`soft` when left out) | A soft shadow under the subject, drawn only on white or a color, and only when everything that touches the ground lies on one line. The answer says whether it was drawn. Use none for something that hangs or lies flat. |
| `--output` | a path | Where the file goes. Without it, beside the photo. |

You get: A PNG of the one thing that was named. It has the photo's own pixel size, and the subject keeps the photo's own pixels. No model draws any of it. It is called photo-no-background.png, photo-on-white.png or photo-on-e9c46a.png, with -no-shadow at the end when that was asked for, unless `--output` names it.

While a yes stands, the same line goes on with the next step and pays it. It never goes above the sum of that yes.

Exit code 0: the finished file is there. 1: it stopped, and `errors` says what to change. 3: it waits for the yes, or the work still runs, so make the same call again. Nothing is paid twice.

## Look before you hand it over
- Open the finished file on white and on a strong color before you hand it over. Compare it with the photo, first at every place that a warning names.
- A photo of 48 megapixels needs about 5 GB of memory. On a small computer, make it smaller first.
- Look at the photo before you name the subject. Name its color, its material and its parts. "The product" is too little when several things stand in the photo.
- Now and then the two models do not agree on what the subject is. Then no finished file is made, you get the plain cut-out with everything that stood out in the photo, and the work is paid for all the same.
- One photo and one subject for each run. Two things that belong together can be named as one, such as "the pair of slippers".
- A thin part in the same tone as the background, such as a wire or a strap, can be lost. The answer names the place when a larger part seems to be missing, or was taken away as not named.
- Where a dark thing stands on a dark floor and the photo shows no line between them, the edge there is a guess.
- Fur, wool and hair keep most of their tufts and lose the fine ends, such as whiskers, single hairs, the tuft of an ear and the soft tip of a tail. No warning names these. At web size it looks clean, and in a large print it does not.
- Through the holes of a colander or a basket its own back wall often shows. That wall stays, and a hole with the room behind it is opened. Where both have the same color, as with a white rack before a white wall or a white inside behind green holes, it can go wrong. The answer says how many openings to compare.
- The finest gaps, such as those of a mesh, a cane seat or the two blades of a bicycle fork, can keep what was seen through them.
- A thing that lies flat gets a shadow at its lower edge on white or a color, as if it stood there. Ask for it without a shadow.

## When something stops
- **The answer says that nobody can tell which part is the subject:** Both requests are paid. Open the plain cut-out in `files`. If only the right thing is on it, use it and say that it is the plain one. If not, name the subject in other words, show the new price and wait for a new yes.
- **No key is set:** Ask the person to make a key at https://openclips.ai/settings/api and to set OPENCLIPS_API_KEY themselves. Never ask for it in the chat. There is no way without a key.
- **The credits are not enough:** An API key spends top-up credits only. Say that, and let the person decide.
- **The picture is transparent already, or is a video:** Nothing was paid. Do what `fix` says.
- **The file named in --output is there already:** Name another file. The command never replaces a file that it did not make.
- **The exit code is 3 after a yes:** The work still runs, often for two or three minutes. Make the same call again. It is not paid twice.
- **A step made no file, such as when the service was busy:** The answer says what was paid. Make the call without its yes to see a price for the rest, and wait for a new yes. What is made is not paid again.
