# Models kept in the Renderer Kit

`face_detection_yunet_2023mar.onnx` is YuNet, a small face detector from the OpenCV Zoo
(`opencv/opencv_zoo`, `models/face_detection_yunet`). `adapters/face.py` runs it locally through
`cv2.FaceDetectorYN` (`detect_face_box` and `compute_safe_framing`) to find a presenter's eyes in
every frame of a take so the eyes stay in the platform's safe band (`EYE_BAND = (0.28, 0.37)`). It
costs nothing to run.

- sha256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` (227 KB)
- License: MIT, in `LICENSE-yunet.txt`.

The file is bundled here (and packaged with `openclips-core`) because the OpenCV 5 wheel ships no
face model and no `CascadeClassifier`.
