"""Temporary file storage with random names, active-file protection and expiry.

Reference audio and generated WAVs live here. They are never committed to the
repository (see .gitignore) and are deleted after JOB_TTL_SECONDS. Files that
are queued or actively being written are protected from the reaper.
"""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from pathlib import Path

WAV_SUFFIX = ".wav"
UPLOAD_SUFFIX = ".ref"


class FileStore:
    def __init__(self, tmp_dir: Path, ttl_seconds: int, cleanup_interval: int) -> None:
        self._tmp_dir = Path(tmp_dir).expanduser().resolve()
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        self._ttl = ttl_seconds
        self._interval = cleanup_interval
        self._stop = False
        self._lock = threading.Lock()
        self._protected: set[str] = set()
        self._thread = threading.Thread(target=self._reap_loop, name="freevoice-cleanup", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def _random_name(self, suffix: str) -> str:
        return uuid.uuid4().hex + suffix

    @staticmethod
    def _key(path: Path) -> str:
        return str(Path(path).expanduser().absolute())

    def _confined(self, path: Path) -> bool:
        return Path(path).expanduser().absolute().parent == self._tmp_dir

    def save_upload(self, data: bytes, original_name: str = "") -> Path:
        suffix = UPLOAD_SUFFIX
        if original_name:
            ext = os.path.splitext(original_name)[1].lower()
            if re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
                suffix = ext
        path = self._tmp_dir / self._random_name(suffix)
        path.write_bytes(data)
        self._touch(path)
        return path

    def save_wav(self, data: bytes) -> Path:
        path = self._tmp_dir / self._random_name(WAV_SUFFIX)
        path.write_bytes(data)
        self._touch(path)
        return path

    def new_wav_path(self) -> Path:
        """Reserve a random output name for the inference runtime."""
        return self._tmp_dir / self._random_name(WAV_SUFFIX)

    def protect(self, path: Path) -> None:
        """Prevent expiry while a file is queued or being inferred/written."""
        with self._lock:
            self._protected.add(self._key(path))

    def release(self, path: Path) -> None:
        with self._lock:
            self._protected.discard(self._key(path))

    def register(self, path: Path) -> None:
        """Mark an existing temporary file as managed by the expiry reaper."""
        if not self._confined(path):
            raise ValueError("Temporary file is outside the configured store")
        self._touch(Path(path))

    def _touch(self, path: Path) -> None:
        now = time.time()
        try:
            os.utime(path, (now, now))
        except OSError:
            pass

    def exists(self, path: Path) -> bool:
        p = Path(path).expanduser().absolute()
        return p.is_file() and p.parent == self._tmp_dir

    def read(self, path: Path) -> bytes:
        if not self.exists(path):
            raise FileNotFoundError(str(path))
        self._touch(path)
        return Path(path).read_bytes()

    def delete(self, path: Path) -> None:
        p = Path(path).expanduser().absolute()
        if not self._confined(p):
            return
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
        self.release(p)

    def _reap(self) -> None:
        now = time.time()
        expired = now - self._ttl
        with self._lock:
            protected = set(self._protected)
        for path in self._tmp_dir.iterdir():
            if not path.is_file() or self._key(path) in protected:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if mtime < expired:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _reap_loop(self) -> None:
        while not self._stop:
            time.sleep(self._interval)
            try:
                self._reap()
            except Exception:  # pragma: no cover - defensive
                pass
