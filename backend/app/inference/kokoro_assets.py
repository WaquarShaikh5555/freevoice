"""Hash-checked Kokoro-82M ONNX assets.

The model weights are deliberately not committed.  The npm tarball contains six
shards of the same 92 MB quantized ONNX file published by yakhyo/kokoro-onnx;
we verify the reconstructed file against that release's published digest.  The
voice tensors and tokenizer come from the official GitHub repository and are
verified independently before they are used.

Set KOKORO_MODEL_DIR to a pre-populated directory to avoid network access during
startup.  Otherwise the background model loader downloads missing assets once.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tarfile
import tempfile
import urllib.request
from pathlib import Path

MODEL_FILENAME = "kokoro-v1.0-quant.onnx"
MODEL_SIZE = 92_361_116
MODEL_SHA256 = "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478"
MODEL_TARBALL_URL = (
    "https://registry.npmjs.org/kokoro-q8-shards/-/"
    "kokoro-q8-shards-1.0.0.tgz"
)
MODEL_TARBALL_SHA256 = "94b79d3f877a5f6d1f0b8b081fd2b7d2f4f33cefb1210400d2cf67431f8d57b8"
GITHUB_CONTENTS_URL = "https://api.github.com/repos/yakhyo/kokoro-onnx/contents"
TOKENIZER_FILENAME = "tokenizer.json"
TOKENIZER_SHA256 = "77a02c8e164413299b4b4c403b14f8e0e1c1b727db4d46a09d6327b861060a34"

# Keep this order aligned with the official kokoro-onnx voice catalog.
VOICE_IDS = (
    "af_heart", "af_bella", "af_nicole", "af_aoede", "af_kore", "af_sarah",
    "af_alloy", "af_nova", "af_sky", "af_jessica", "af_river",
    "am_fenrir", "am_michael", "am_puck", "am_echo", "am_eric", "am_liam",
    "am_onyx", "am_santa", "am_adam",
    "bf_emma", "bf_isabella", "bf_alice", "bf_lily",
    "bm_fable", "bm_george", "bm_lewis", "bm_daniel",
)
VOICE_SHA256 = {
    "af_alloy": "c4a6b876047fd7fb472edf4ebd63cfac7c3b958a7cae7c106e8f038ca6308c45",
    "af_aoede": "4a004c33430762e2461eedb2013fad808ef4ab3121f5300f554476caf58d8361",
    "af_bella": "f69d836209b78eb8c66e75e3cda491e26ea838a3674257e9d4e5703cbaf55c8b",
    "af_heart": "d583ccff3cdca2f7fae535cb998ac07e9fcb90f09737b9a41fa2734ec44a8f0b",
    "af_jessica": "a240a5e3c15b43563d6e923bdca8ef5613a23471d9b77653694012435df23bd8",
    "af_kore": "9be5221b6a941c04b561959b8ff0b06e809444dcc4ab7e75a7b23606f691819e",
    "af_nicole": "cd2191ab31b914ed7b318416b0e4440fdf392ddad9106a060819aa600a64f59a",
    "af_nova": "18778272caa0d0eebaea251c35fd635f038434f9eee5e691d02a174bd328414f",
    "af_river": "00a2bcf82b1d86e8f19902ede58c65ccf6c0e43b44b7d74fad54e5d8933c9c30",
    "af_sarah": "4409fbc125afabacc615d94db5398d847006a737b0247d6892b7a9a0007a2f0a",
    "af_sky": "4435255c9744f3f31659e0d714ab7689bf65d9e77ec1cce060f083912614f0b9",
    "am_adam": "162b035ed91cfc48b6046982184c645f72edcdd1b82843347f605d7bf7b15716",
    "am_echo": "3968b92c3c4cd1c4416dbded36c13eaa388a90d5788d02a13e4d781f5f8cf3c3",
    "am_eric": "e8b5be17edd1e3636901ce7598baafe2dc8dd8ff707a0c23bf9e461add7e2832",
    "am_fenrir": "c27989f741f7ee34d273a39d8a595cc0837d35f5ced9a29b7cc162614616df43",
    "am_liam": "52403be32fd047c6a44517cb0bcd6b134f2a18baa73e70ef41651e0eab921ade",
    "am_michael": "1d1f21dd8da39c30705cd4c75d039d265e9bc4a2a93ed09bc9e1b1225eb95ba1",
    "am_onyx": "da5d135b424164916d75a68ffb4c2abce3d7d5ccc82dd1ee6cf447ce286145e6",
    "am_puck": "fcf73c989033e9233e0b98713eca600c8c74dcc1614b37009d5450ff4a2274a0",
    "am_santa": "61150cf726ab6c5ed7a99f90a304f91f5a72c00c592e89ec94e5df11c319227a",
    "bf_alice": "08afa6ba24da61ea5e8efa139e5aadc938d83f0a6da5a900adaf763ac1da5573",
    "bf_emma": "669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73",
    "bf_isabella": "3754352c4aaa46d17f27654ab7518d65b62ad6163a0f55a5f4330c2da2c4e94f",
    "bf_lily": "5e0ee32ebe64a467124976b14e69590746f1c4ce41a12b587a50c862edfea335",
    "bm_daniel": "6b3194bbceffb746733cbc22c8f593dd44e401a71d53895a2dca891bc595a1e8",
    "bm_fable": "f889083196807b4adb15e9204252165f503b8d33d3982e681c52443c49d798f1",
    "bm_george": "c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc",
    "bm_lewis": "b8f671cef828c30e66fdf0b0756a76bba58f6bb3398cbbf27058642acbcedb97",
}


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _matches(path: Path, expected_hash: str, expected_size: int | None = None) -> bool:
    if not path.is_file():
        return False
    if expected_size is not None and path.stat().st_size != expected_size:
        return False
    return sha256_file(path) == expected_hash


def _download(url: str, destination: Path) -> None:
    """Download to a sibling temporary file, never exposing a partial asset."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "FreeVoice/1.0"})
    temporary = destination.with_name(f".{destination.name}.download")
    try:
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open("wb") as output:
            for block in iter(lambda: response.read(1024 * 1024), b""):
                output.write(block)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _download_github_file(relative_path: str, destination: Path, expected_hash: str) -> None:
    request = urllib.request.Request(
        f"{GITHUB_CONTENTS_URL}/{relative_path}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "FreeVoice/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.load(response)
    if payload.get("encoding") != "base64" or not payload.get("content"):
        raise RuntimeError(f"GitHub did not return file content for {relative_path}")
    data = base64.b64decode(payload["content"])
    if hashlib.sha256(data).hexdigest() != expected_hash:
        raise RuntimeError(f"Hash verification failed for {relative_path}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".kokoro-", delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
    try:
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _download_model(root: Path) -> None:
    """Reassemble and verify the six npm shards without extracting arbitrary paths."""
    archive_path = root / ".kokoro-q8-shards.tgz"
    model_path = root / MODEL_FILENAME
    _download(MODEL_TARBALL_URL, archive_path)
    temporary = root / f".{MODEL_FILENAME}.download"
    try:
        if sha256_file(archive_path) != MODEL_TARBALL_SHA256:
            raise RuntimeError("Kokoro npm archive failed SHA-256 verification")
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = {
                member.name: member
                for member in archive.getmembers()
                if member.isfile() and member.name.startswith("package/kokoro-q8.part")
            }
            expected_names = [f"package/kokoro-q8.part{index}.bin" for index in range(6)]
            if set(members) != set(expected_names):
                raise RuntimeError("The Kokoro npm archive does not contain the expected six shards")
            if sum(members[name].size for name in expected_names) != MODEL_SIZE:
                raise RuntimeError("The Kokoro shard sizes do not match the official model")
            with temporary.open("wb") as output:
                for name in expected_names:
                    source = archive.extractfile(members[name])
                    if source is None:
                        raise RuntimeError(f"Could not read Kokoro shard {name}")
                    with source:
                        for block in iter(lambda: source.read(1024 * 1024), b""):
                            output.write(block)
        if temporary.stat().st_size != MODEL_SIZE or sha256_file(temporary) != MODEL_SHA256:
            raise RuntimeError("Reconstructed Kokoro model failed SHA-256 verification")
        os.replace(temporary, model_path)
    finally:
        temporary.unlink(missing_ok=True)
        archive_path.unlink(missing_ok=True)


def kokoro_assets_present(model_dir: str | Path) -> bool:
    root = Path(model_dir).expanduser().resolve()
    if not _matches(root / MODEL_FILENAME, MODEL_SHA256, MODEL_SIZE):
        return False
    if not _matches(root / "models" / TOKENIZER_FILENAME, TOKENIZER_SHA256):
        return False
    return all(
        _matches(root / "voices" / f"{voice}.bin", VOICE_SHA256[voice])
        for voice in VOICE_IDS
    )


def ensure_kokoro_assets(model_dir: str | Path) -> Path:
    """Return a verified local asset directory, downloading only missing files."""
    root = Path(model_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    if not _matches(root / MODEL_FILENAME, MODEL_SHA256, MODEL_SIZE):
        _download_model(root)
    tokenizer = root / "models" / TOKENIZER_FILENAME
    if not _matches(tokenizer, TOKENIZER_SHA256):
        _download_github_file(f"models/{TOKENIZER_FILENAME}", tokenizer, TOKENIZER_SHA256)
    for voice in VOICE_IDS:
        destination = root / "voices" / f"{voice}.bin"
        if not _matches(destination, VOICE_SHA256[voice]):
            _download_github_file(f"voices/{voice}.bin", destination, VOICE_SHA256[voice])
    if not kokoro_assets_present(root):
        raise RuntimeError("Kokoro assets are incomplete after verification")
    return root
