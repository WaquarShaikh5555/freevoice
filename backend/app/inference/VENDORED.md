# Vendored MOSS ONNX runtime

Source: https://github.com/OpenMOSS/MOSS-TTS-Nano
Inspected revision: `dc75ef90620157bc73cd2950614c79b4eba3ee01` (`main`).
License: Apache-2.0; see `UPSTREAM_LICENSE.txt`.

Vendored files:

- `ort_cpu_runtime.py`
- `onnx_tts_runtime.py`
- `text_normalization_pipeline.py`
- `tts_robust_normalizer_single_script.py`
- `moss_tts_nano/defaults.py`

FreeVoice changes are limited to package-relative imports, removal of the
unused PyTorch/torchaudio imports, a SoundFile/SciPy reference-audio loader, and
passing the optional reference transcript through the existing normalization
API. Each change is marked `FREEVoice PATCH`. The model architecture and ONNX
request generation remain the official implementation.

When upgrading upstream, compare these files rather than overwriting them
blindly; preserve the license and review every patch. Model weights are not
stored in this directory.
