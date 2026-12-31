'use client';

import { useEffect, useRef, useState } from 'react';
import { blobToMp3, formatBytes, formatDuration } from '@/lib/audio';

const MAX_RECORD_SECONDS = 60;
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
// Leave room for multipart fields and boundaries below Vercel's 4.5 MB
// request-body ceiling. Smaller source files are uploaded unchanged.
const DIRECT_UPLOAD_BYTES = 4 * 1024 * 1024;

type ReferenceChange = (file: File | null, preview?: File | null) => void;

export function ReferenceRecorder({ value, previewValue, onChange }: {
  value: File | null;
  previewValue?: File | null;
  onChange: ReferenceChange;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const secondsRef = useRef(0);
  const startedAtRef = useRef(0);
  const [recording, setRecording] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState('');
  const [previewUrl, setPreviewUrl] = useState('');
  const preview = previewValue === undefined ? value : previewValue;

  useEffect(() => {
    if (!preview) { setPreviewUrl(''); return; }
    const url = URL.createObjectURL(preview);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [preview]);

  useEffect(() => () => {
    if (timerRef.current) window.clearInterval(timerRef.current);
    if (recorderRef.current?.state === 'recording') recorderRef.current.stop();
    streamRef.current?.getTracks().forEach((track) => track.stop());
  }, []);

  const stopTracks = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (timerRef.current) { window.clearInterval(timerRef.current); timerRef.current = null; }
  };

  const startRecording = async () => {
    setError('');
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('Microphone recording is not supported in this browser. You can upload an audio file instead.');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const preferred = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
        .find((type) => MediaRecorder.isTypeSupported(type));
      const recorder = new MediaRecorder(stream, preferred ? { mimeType: preferred } : undefined);
      recorderRef.current = recorder;
      chunksRef.current = [];
      recorder.ondataavailable = (event) => { if (event.data.size) chunksRef.current.push(event.data); };
      recorder.onerror = () => { setError('The microphone recording failed. Please try again.'); stopTracks(); setRecording(false); };
      recorder.onstop = async () => {
        setPreparing(true);
        try {
          const recorded = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
          if (!recorded.size) throw new Error('No audio was captured.');
          const mp3 = await blobToMp3(recorded, 'microphone.mp3');
          if (mp3.size > MAX_UPLOAD_BYTES) throw new Error('The compressed recording is larger than 10 MB.');
          const previewExtension = recorded.type.includes('mp4') ? 'm4a' : 'webm';
          const preview = new File([recorded], `microphone-recording.${previewExtension}`, { type: recorded.type });
          onChange(mp3, preview);
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : 'Could not prepare the recording.');
        } finally {
          setPreparing(false);
          setRecording(false);
          secondsRef.current = 0;
          setSeconds(0);
          stopTracks();
          chunksRef.current = [];
        }
      };
      recorder.start(250);
      setRecording(true);
      startedAtRef.current = Date.now();
      secondsRef.current = 0;
      setSeconds(0);
      timerRef.current = window.setInterval(() => {
        secondsRef.current = Math.floor((Date.now() - startedAtRef.current) / 1000);
        setSeconds(secondsRef.current);
        if (secondsRef.current >= MAX_RECORD_SECONDS && recorder.state === 'recording') recorder.stop();
      }, 1000);
    } catch (cause) {
      stopTracks();
      setError(cause instanceof DOMException && cause.name === 'NotAllowedError'
        ? 'Microphone permission was denied. Allow access or upload a file instead.'
        : 'Could not access the microphone. You can upload a file instead.');
    }
  };

  const stopRecording = () => {
    if (recorderRef.current?.state === 'recording') recorderRef.current.stop();
  };

  const chooseFile = async (file?: File) => {
    setError('');
    if (!file) return;
    if (file.size > MAX_UPLOAD_BYTES) { setError('Audio is larger than 10 MB.'); return; }
    if (file.size === 0) { setError('The selected file is empty.'); return; }
    if (file.size <= DIRECT_UPLOAD_BYTES) {
      onChange(file, file);
      return;
    }
    setPreparing(true);
    try {
      const baseName = file.name.replace(/\.[^.]+$/, '') || 'reference';
      const mp3 = await blobToMp3(file, `${baseName}.mp3`);
      if (mp3.size > MAX_UPLOAD_BYTES) throw new Error('The compressed audio is larger than 10 MB.');
      onChange(mp3, file);
    } catch (cause) {
      setError(cause instanceof Error
        ? `Could not prepare this audio file: ${cause.message}`
        : 'Could not prepare this audio file. Try a smaller recording.');
    } finally {
      setPreparing(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <button type="button" className="btn-secondary" onClick={() => inputRef.current?.click()} disabled={recording || preparing}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 16V4m0 0L7 9m5-5 5 5M5 20h14" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>
          Upload audio
        </button>
        <button type="button" className={recording ? 'btn-secondary !border-red-800 !text-red-200' : 'btn-secondary'} onClick={recording ? stopRecording : startRecording} disabled={preparing}>
          <span className={`h-2 w-2 rounded-full ${recording ? 'animate-pulse bg-red-400' : 'bg-accent'}`} />
          {recording ? `Stop · ${formatDuration(seconds)}` : 'Record microphone'}
        </button>
      </div>
      <input
        ref={inputRef}
        type="file"
        className="hidden"
        accept=".wav,.flac,.ogg,.mp3,audio/wav,audio/flac,audio/ogg,audio/mpeg"
        onChange={(event) => { chooseFile(event.target.files?.[0]); event.target.value = ''; }}
      />
      <p className="text-xs leading-5 text-muted">WAV, FLAC, OGG or MP3 · up to 10 MB · 2–60 seconds. Large uploads and microphone recordings are converted to MP3 in your browser to stay below the upload limit.</p>
      {error && <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/20 p-3 text-sm text-red-200">{error}</p>}
      {preparing && <p className="text-sm text-accent">Preparing your recording…</p>}
      {value && previewUrl && (
        <div className="rounded-xl border border-line bg-[#0d0f11] p-4">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-white">{value.name}</p>
              <p className="mt-1 text-xs text-muted">{formatBytes(value.size)} · ready for preview</p>
            </div>
            <button type="button" className="shrink-0 text-xs text-muted underline underline-offset-4 hover:text-white" onClick={() => onChange(null, null)} disabled={preparing}>Remove</button>
          </div>
          <audio className="h-11 w-full" controls src={previewUrl} />
        </div>
      )}
    </div>
  );
}
