# Third-Party Notices

OpenClips is released under the MIT License (see [LICENSE](LICENSE)). The repository also bundles the following third-party offline runtime assets under their respective licenses:

| Component | Path | License | Notice File |
|---|---|---|---|
| **Bundled Desktop Fonts** (Inter, Baskervville, Cormorant Garamond, JetBrains Mono, Lora, Oswald, Plus Jakarta Sans, TikTok Sans) | `kit/fonts/` | SIL Open Font License 1.1 (`OFL-1.1`) | `kit/fonts/*-OFL.txt` |
| **Three.js** (`three.min.js`, `three-studio/`) | `kit/vendor/` | MIT License | [kit/vendor/THREE-LICENSE.txt](kit/vendor/THREE-LICENSE.txt), [kit/vendor/three-studio/LICENSES.txt](kit/vendor/three-studio/LICENSES.txt) |
| **Camera Shakify** ("The Closeup", by Ian Hubert and Nathan Vegdahl) | `kit/video/hand.json` | CC0 1.0 Universal (the recorded data only, no code) | [source](https://github.com/EatTheFuture/camera_shakify/blob/master/LICENSE_DATA.md) |
| **N8AO** (`N8AO.js`) | `kit/vendor/three-studio/` | CC0 1.0 Universal / ISC | [kit/vendor/three-studio/LICENSES.txt](kit/vendor/three-studio/LICENSES.txt) |
| **HyperFrames** 0.9.75 (HeyGen), not bundled: setup fetches the renderer once from npm, and the preview of a film plays it with the renderer's own player script from that copy | `~/.npm/_npx/` | Apache License 2.0 | [source](https://github.com/heygen-com/hyperframes) |
| **HyperFrames** cut detection (HeyGen): the way cuts are told from movement, and its thresholds, rewritten in Python and changed | `adapters/video_measure.py` | Apache License 2.0 | [source](https://github.com/heygen-com/hyperframes) |
| **PP-OCRv5 text reader** (PaddlePaddle), not bundled: `translate-image-ad` and `upscale-video` fetch it once from Hugging Face, by a pinned checksum | `~/.local/share/openclips/models/reader/` | Apache License 2.0 | [model page](https://huggingface.co/PaddlePaddle) |
| **Whisper small** (OpenAI, converted by Systran), **faster-whisper**, **CTranslate2**, **tokenizers** and **tqdm**, not bundled: `add-captions-to-video` fetches them once, by pinned checksums | `~/.local/share/openclips/engines/` | MIT, Apache License 2.0 (tokenizers), MPL 2.0 and MIT (tqdm) | [kit/models/engines.yaml](kit/models/engines.yaml) |
| **BiRefNet lite** (Peng Zheng) and **ONNX Runtime**, not bundled: `remove-background` fetches them once, by pinned checksums | `~/.local/share/openclips/engines/` | MIT | [kit/models/engines.yaml](kit/models/engines.yaml) |
| **PP-OCRv3 text detector ONNX** (OpenCV Zoo) | `kit/models/text_detection_en_ppocrv3_2023may.onnx` | Apache License 2.0 | [LICENSE-ppocr.txt](kit/models/LICENSE-ppocr.txt) |
| **U2-Netp ONNX** (U-2-Net) | `kit/models/u2netp.onnx` | Apache License 2.0 | [LICENSE-u2net.txt](kit/models/LICENSE-u2net.txt) |
| **YuNet Face Detector ONNX** | `kit/models/` | MIT License | [kit/models/LICENSE-yunet.txt](kit/models/LICENSE-yunet.txt) |
