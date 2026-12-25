# Third-Party Notices

OpenClips is released under the MIT License (see [LICENSE](LICENSE)). The repository also bundles the following third-party offline runtime assets under their respective licenses:

| Component | Path | License | Notice File |
|---|---|---|---|
| **Bundled Desktop Fonts** (Inter, Baskervville, Cormorant Garamond, JetBrains Mono, Oswald, Plus Jakarta Sans, TikTok Sans) | `kit/fonts/` | SIL Open Font License 1.1 (`OFL-1.1`) | `kit/fonts/*-OFL.txt` |
| **Three.js** (`three.min.js`, `three-studio/`) | `kit/vendor/` | MIT License | [kit/vendor/THREE-LICENSE.txt](kit/vendor/THREE-LICENSE.txt), [kit/vendor/three-studio/LICENSES.txt](kit/vendor/three-studio/LICENSES.txt) |
| **N8AO** (`N8AO.js`) | `kit/vendor/three-studio/` | CC0 1.0 Universal / ISC | [kit/vendor/three-studio/LICENSES.txt](kit/vendor/three-studio/LICENSES.txt) |
| **PP-OCRv5 text reader** (PaddlePaddle), not bundled: `translate-image-ad` and `upscale-video` fetch it once from Hugging Face, by a pinned checksum | `~/.local/share/openclips/models/reader/` | Apache License 2.0 | [model page](https://huggingface.co/PaddlePaddle) |
| **PP-OCRv3 text detector ONNX** (OpenCV Zoo) | `kit/models/text_detection_en_ppocrv3_2023may.onnx` | Apache License 2.0 | [LICENSE-ppocr.txt](kit/models/LICENSE-ppocr.txt) |
| **U2-Netp ONNX** (U-2-Net) | `kit/models/u2netp.onnx` | Apache License 2.0 | [LICENSE-u2net.txt](kit/models/LICENSE-u2net.txt) |
| **YuNet Face Detector ONNX** | `kit/models/` | MIT License | [kit/models/LICENSE-yunet.txt](kit/models/LICENSE-yunet.txt) |
