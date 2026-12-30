# Model and dependency licenses

Verified on 2026-12-29. Repository/source license and weight-artifact license are
tracked separately; the source repository license was not assumed to cover model
weights.

## Model and weights

| Artifact | License evidence | Revision / notes |
| --- | --- | --- |
| `OpenMOSS/MOSS-TTS-Nano` source | Apache-2.0 in the GitHub repository `LICENSE` | Inspected `main` at `dc75ef90620157bc73cd2950614c79b4eba3ee01`; vendored runtime notice is in `backend/app/inference/UPSTREAM_LICENSE.txt`; root `LICENSE` is Apache-2.0. |
| `OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX` | Hugging Face API `cardData.license: apache-2.0` and `license:apache-2.0` tag | SHA `1a901c370ea95b087bb36ed0b6e227c51c9801ef`; API reported 672,111,511 bytes of storage at verification. |
| `OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX` | Hugging Face API `cardData.license: apache-2.0` and `license:apache-2.0` tag | SHA `ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae`; API reported 90,555,125 bytes of storage at verification. |
| `OpenMOSS-Team/MOSS-TTS-Nano-100M` (main model card) | Hugging Face API `cardData.license: apache-2.0` | SHA `06763950eac213fec40672af7aed85b025716a59`; its language metadata lists the 20 codes used by FreeVoice. |

The two ONNX repositories are public and not gated according to the API responses.
Their combined reported storage is about 763 MB decimal (about 727 MiB), before
runtime/cache overhead. Weights are downloaded at startup and are **not committed**
to this repository. Re-check the model cards before redistributing or changing
revisions.

Source URLs:

- https://github.com/OpenMOSS/MOSS-TTS-Nano
- https://huggingface.co/api/models/OpenMOSS-Team/MOSS-TTS-Nano-100M-ONNX
- https://huggingface.co/api/models/OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX
- https://huggingface.co/api/models/OpenMOSS-Team/MOSS-TTS-Nano-100M

## Python dependencies

The following are the direct dependencies in `backend/requirements.txt`; their
respective package licenses apply in addition to the model licenses:

| Package | License |
| --- | --- |
| FastAPI | MIT |
| Starlette (FastAPI dependency) | BSD-3-Clause |
| Uvicorn | BSD-3-Clause |
| pydantic | MIT |
| onnxruntime | MIT |
| NumPy | BSD-3-Clause |
| SentencePiece | Apache-2.0 |
| SoundFile / libsndfile | BSD-3-Clause ( SoundFile package; libsndfile has its own LGPL notice in some distributions) |
| SciPy | BSD-3-Clause |
| huggingface_hub | Apache-2.0 |

Check the installed distribution metadata when pinning or redistributing a
specific version. `WeTextProcessing` and `pynini` are not installed by default;
if `ENABLE_WETEXT=true` is enabled, review their licenses and platform packages
separately before deployment.

## Frontend dependencies

Next.js, React, React DOM, Tailwind CSS, PostCSS, and Autoprefixer are
MIT-licensed packages; TypeScript is Apache-2.0. Versions are locked by
`frontend/package-lock.json`.
The Cloudflare Pages Function is original FreeVoice code under the root Apache-2.0
license. No paid API SDK or commercial inference provider is included.
