# Models kept in the Renderer Kit

`face_detection_yunet_2023mar.onnx` is YuNet, a small face detector from the OpenCV Zoo
(`opencv/opencv_zoo`, `models/face_detection_yunet`). `adapters/face.py` runs it locally through
`cv2.FaceDetectorYN` (`detect_face_box` and `compute_safe_framing`) to find a presenter's eyes in
every frame of a take so the eyes stay in the platform's safe band (`EYE_BAND = (0.28, 0.37)`). It
costs nothing to run.

- sha256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` (227 KB)
- License: MIT, in `LICENSE-yunet.txt`.

`letters.npy` tells whether rows of letters stand in a picture, without reading them. OpenClips made it from text in
the fonts of the Kit, set on its own photos, and `adapters/letters_seen.py` uses it. It has the license of this repository.

`engines.yaml` lists what is not bundled: the open models and programs behind the free ways of `add-captions-to-video` and
`remove-background`, each file with its address, its size and its sha256. `adapters/engines.py` fetches them when the tool is first
used and keeps them in `~/.local/share/openclips/engines`. All of them are free for commercial use. Before a model is added there, read the license of its
weights and not only of its code: the RMBG models of BRIA, for example, are not free for that.

The face model is bundled here (and packaged with `openclips-core`) because the OpenCV 5 wheel ships no
face model and no `CascadeClassifier`.
