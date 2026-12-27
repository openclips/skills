# Models that find words and things in a picture

`text_detection_en_ppocrv3_2023may.onnx` is the text detector of PP-OCRv3, from the OpenCV Zoo
(`opencv/opencv_zoo`, `models/text_detection_ppocr`). It finds rows of letters and reads none of them.
`adapters/reshape_clip.py` uses it, so that no caption or title is cut when a film gets another shape.

- sha256: `03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587` (2.4 MB)
- License: Apache 2.0, in `LICENSE-ppocr.txt`.

`u2netp.onnx` is the small U2-Net, which finds what stands in front in a picture
(`xuebinqin/U-2-Net`, in the ONNX form that `danielgatis/rembg` publishes). `adapters/reshape_clip.py` uses it to
keep a product, or somebody who is seen from behind, in the frame.

- sha256: `309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8` (4.6 MB)
- License: Apache 2.0, in `LICENSE-u2net.txt`.

Both run through `cv2.dnn` on the processor, about a tenth of a second for a picture, and cost nothing.
