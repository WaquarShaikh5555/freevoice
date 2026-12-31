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

## Optional Kokoro artifacts and dependencies

Kokoro is a separate opt-in engine. Its notices do not replace the MOSS notices
above, and no blanket Apache-2.0 claim is made for the combined optional stack.

| Artifact or package | Evidence inspected | Status / required review |
| --- | --- | --- |
| `hexgrad/kokoro` source/model metadata | Repository metadata inspected as Apache-2.0 | Re-check the exact model card and license before redistribution; model weights are not committed. |
| `yakhyo/kokoro-onnx` wrapper | Repository `LICENSE` inspected as MIT | The wrapper license is separate from the model/voice artifact and Python dependencies. |
| Reconstructed `kokoro-v1.0-quant.onnx` | Six npm shards reassemble to 92,361,116 bytes; SHA-256 `fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478`, matching the inspected `yakhyo/kokoro-onnx` release digest | Hash equality verifies provenance/integrity, not a complete license determination. |
| `kokoro-q8-shards@1.0.0` npm package | Package metadata declares Apache-2.0; archive SHA-256 `94b79d3f877a5f6d1f0b8b081fd2b7d2f4f33cefb1210400d2cf67431f8d57b8` | Package metadata does not replace review of the redistributed ONNX artifact and its notices. |
| Kokoro tokenizer and 28 voice tensors | Downloaded from `yakhyo/kokoro-onnx`; each file is SHA-256 verified by `kokoro_assets.py` | Review the source repository's artifact notices before redistributing these files. |
| `misaki==0.9.4` | Installed distribution metadata identifies Apache-2.0 | Optional full English G2P has additional dependencies and a separate spaCy model. |
| `phonemizer-fork==3.3.2` | Installed distribution metadata identifies GNU GPL version 3 | GPL-3.0 notice; review before combining/redistributing the backend. |
| `espeakng-loader==0.2.4` | GitHub repository `thewh1teagle/espeakng-loader` and its `LICENSE` inspected as MIT | The loader license is MIT; its bundled eSpeak NG binary/data notices still require separate review. |
| eSpeak NG | eSpeak NG `COPYING` inspected as GPLv3-or-later | Review the bundled binary/data and combined-distribution terms before redistribution. |
| `num2words` (full G2P extra) | Isolated probe installed 0.5.14; installed metadata identifies LGPL and the upstream repository identifies LGPL-2.1 | Review the exact installed version and LGPL obligations before enabling/redistributing full G2P. |
| spaCy (full G2P extra) | Isolated probe installed 3.8.21; installed metadata identifies MIT | Review the exact version and its dependencies. |
| `en_core_web_sm` (full G2P model) | The official GitHub release asset was identified, but its download redirect failed with a network EOF; the model is not downloaded by FreeVoice | Model license and artifact notices remain unverified; do not claim full-G2P redistribution clearance. |

Source references:

- https://github.com/hexgrad/kokoro
- https://github.com/hexgrad/misaki
- https://github.com/yakhyo/kokoro-onnx
- https://github.com/espeak-ng/espeak-ng
- https://github.com/thewh1teagle/espeakng-loader
- https://github.com/bootphon/phonemizer
- https://github.com/savoirfairelinux/num2words
- https://github.com/explosion/spaCy
- https://www.npmjs.com/package/kokoro-q8-shards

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
