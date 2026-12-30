'use client';

import { useEffect, useRef, useState } from 'react';
import { blobToWav, formatBytes, formatDuration } from '@/lib/audio';

const MAX_RECORD_SECONDS = 60;
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

export function ReferenceRecorder({ value, onChange }: { value: File | null; onChange: (file: File | null) => void }) {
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

  useEffect(() => {
    if (!value) { setPreviewUrl(''); return; }
    const url = URL.createObjectURL(value);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [value]);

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
          const wav = await blobToWav(recorded);
          if (wav.size > MAX_UPLOAD_BYTES) throw new Error('Recording is larger than 10 MB.');
          onChange(new File([wav], 'microphone.wav', { type: 'audio/wav' }));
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

  const chooseFile = (file?: File) => {
    setError('');
    if (!file) return;
    if (file.size > MAX_UPLOAD_BYTES) { setError('Audio is larger than 10 MB.'); return; }
    if (file.size === 0) { setError('The selected file is empty.'); return; }
    onChange(file);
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
      <p className="text-xs leading-5 text-muted">WAV, FLAC, OGG or MP3 · up to 10 MB · 2–60 seconds. Microphone WebM/MP4 recordings are converted to WAV in your browser.</p>
      {error && <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/20 p-3 text-sm text-red-200">{error}</p>}
      {preparing && <p className="text-sm text-accent">Preparing your recording…</p>}
      {value && previewUrl && (
        <div className="rounded-xl border border-line bg-[#0d0f11] p-4">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-white">{value.name}</p>
              <p className="mt-1 text-xs text-muted">{formatBytes(value.size)} · ready for preview</p>
            </div>
            <button type="button" className="shrink-0 text-xs text-muted underline underline-offset-4 hover:text-white" onClick={() => onChange(null)}>Remove</button>
          </div>
          <audio className="h-11 w-full" controls src={previewUrl} />
        </div>
      )}
    </div>
  );
}
