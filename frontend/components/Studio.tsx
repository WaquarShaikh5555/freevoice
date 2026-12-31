'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { API_BASE, CLONE_API_BASE, ApiError, apiRequest, type Capabilities, type Job, type Voice } from '@/lib/api';
import { AudioPlayer } from './AudioPlayer';
import { JobStats } from './JobStats';
import { ProgressBar } from './ProgressBar';
import { ReferenceRecorder } from './ReferenceRecorder';

type Mode = 'tts' | 'clone';

const POLL_INTERVAL_MS = 1200;
const STATUS_REQUEST_TIMEOUT_MS = 10000;
const STATUS_RETRY_INTERVAL_MS = 3000;

function createSubmissionKey(): string {
  const uuid = globalThis.crypto?.randomUUID?.();
  return uuid || `freevoice-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function Studio({ mode }: { mode: Mode }) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [voices, setVoices] = useState<Voice[]>([]);
  const [catalogError, setCatalogError] = useState('');
  const [text, setText] = useState('');
  const [language, setLanguage] = useState('');
  const [voice, setVoice] = useState('');
  const [reference, setReference] = useState<File | null>(null);
  const [referencePreview, setReferencePreview] = useState<File | null>(null);
  const [transcript, setTranscript] = useState('');
  const [consent, setConsent] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [statusError, setStatusError] = useState('');
  const [statusRetry, setStatusRetry] = useState(0);
  const submissionKeyRef = useRef<string | null>(null);
  const submissionSignatureRef = useRef('');

  const loadCatalog = useCallback(async () => {
    const catalogBase = mode === 'clone' ? CLONE_API_BASE : API_BASE;
    try {
      const result = await apiRequest<Capabilities>('/capabilities', undefined, catalogBase);
      setCapabilities(result);
      setCatalogError('');
      if (result.languages.length && !language) setLanguage(result.languages[0].code);
      if (mode === 'tts' && result.voices.length) {
        setVoices(result.voices);
        setVoice((current) => current || result.voices[0].voice);
      } else if (mode === 'tts' && result.model.ready) {
        try {
          const actualVoices = await apiRequest<Voice[]>('/voices', undefined, catalogBase);
          setVoices(actualVoices);
          setVoice((current) => current || actualVoices[0]?.voice || '');
        } catch {
          setVoices([]);
        }
      }
    } catch (cause) {
      setCatalogError(cause instanceof Error ? cause.message : 'The backend is unavailable.');
    }
  }, [language, mode]);

  useEffect(() => { loadCatalog(); }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (capabilities?.model.ready || (mode === 'clone' && capabilities?.model.clone_worker_ready)) return;
    const timer = window.setInterval(loadCatalog, 5000);
    return () => window.clearInterval(timer);
  }, [capabilities?.model.ready, capabilities?.model.clone_worker_ready, loadCatalog, mode]);

  useEffect(() => {
    const jobId = job?.job_id;
    const status = job?.status;
    const jobBase = job?.mode === 'clone' ? CLONE_API_BASE : API_BASE;
    if (!jobId || (status !== 'queued' && status !== 'processing')) return;

    let cancelled = false;
    let timer: number | null = null;
    let requestController: AbortController | null = null;
    let requestTimeout: number | null = null;
    let consecutiveErrors = 0;

    const poll = async () => {
      if (cancelled) return;
      const controller = new AbortController();
      requestController = controller;
      requestTimeout = window.setTimeout(() => controller.abort(), STATUS_REQUEST_TIMEOUT_MS);
      let terminal = false;

      try {
        const updated = await apiRequest<Job>(`/jobs/${jobId}`, {
          cache: 'no-store',
          signal: controller.signal,
        }, jobBase);
        if (cancelled) return;
        terminal = updated.status === 'completed' || updated.status === 'failed';
        consecutiveErrors = 0;
        setJob(updated);
        setStatusError('');
      } catch (cause) {
        if (!cancelled) {
          const notFound = cause instanceof ApiError && cause.status === 404;
          if (notFound) {
            // A durable job can expire or an older backend can lose its
            // in-memory row on restart. Stop polling rather than saying it is
            // still running, and leave a useful new-generation action.
            terminal = true;
            consecutiveErrors = 0;
            setJob((current) => current && current.job_id === jobId
              ? {
                  ...current,
                  status: 'failed',
                  error: 'This job is no longer available. It may have expired or was interrupted by a backend restart. Start a new generation; your inputs are still here.',
                }
              : current);
            setStatusError(`Job ${jobId} was not found. It is not possible to confirm that it is still running.`);
          } else {
            consecutiveErrors += 1;
            const timedOut = cause instanceof Error && cause.name === 'AbortError';
            setStatusError(timedOut
              ? 'Status check timed out. The last known state is shown; retrying automatically.'
              : cause instanceof Error
                ? `${cause.message} Retrying the status check.`
                : 'Could not check the job status. Retrying automatically.');
          }
        }
      } finally {
        if (requestTimeout !== null) {
          window.clearTimeout(requestTimeout);
          requestTimeout = null;
        }
        // A status response can remain "processing" for many polls. Always
        // schedule the next check until a terminal status is received.
        if (!cancelled && !terminal) {
          timer = window.setTimeout(
            poll,
            consecutiveErrors > 0 ? STATUS_RETRY_INTERVAL_MS : POLL_INTERVAL_MS,
          );
        }
      }
    };

    timer = window.setTimeout(poll, 250);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      if (requestTimeout !== null) window.clearTimeout(requestTimeout);
      requestController?.abort();
    };
  }, [job?.job_id, job?.status, job?.mode, statusRetry]); // eslint-disable-line react-hooks/exhaustive-deps

  const working = submitting || job?.status === 'queued' || job?.status === 'processing';
  const modelReady = Boolean(
    capabilities?.model.ready || (mode === 'clone' && capabilities?.model.clone_worker_ready),
  );
  const modelFailed = capabilities?.model.state === 'failed';
  const languages = capabilities?.languages || [];
  const cloneAvailable = capabilities?.modes.includes('clone') ?? true;
  const cloneUnavailable = mode === 'clone' && !cloneAvailable;
  const canGenerate = useMemo(() => {
    if (!modelReady || working || cloneUnavailable) return false;
    if (!text.trim() || !language) return false;
    if (mode === 'tts') return Boolean(voice);
    return Boolean(reference && transcript.trim() && consent);
  }, [modelReady, working, cloneUnavailable, text, language, mode, voice, reference, transcript, consent]);

  const generate = async () => {
    setError('');
    setStatusError('');
    if (cloneUnavailable) {
      setError('The voice-cloning backend is unavailable. Kokoro built-in voices cannot be used as a clone source.');
      return;
    }
    const signature = mode === 'tts'
      ? JSON.stringify({ text, language, voice })
      : JSON.stringify({
          text,
          language,
          transcript,
          consent,
          reference: reference
            ? { name: reference.name, size: reference.size, lastModified: reference.lastModified }
            : null,
        });
    const terminalJob = job?.status === 'completed' || job?.status === 'failed';
    // Reuse the key after an uncertain initial response so the backend can
    // return the accepted job. A terminal job or edited inputs start a new
    // logical request with a fresh key.
    if (terminalJob || !submissionKeyRef.current || submissionSignatureRef.current !== signature) {
      submissionKeyRef.current = createSubmissionKey();
      submissionSignatureRef.current = signature;
    }
    const idempotencyKey = submissionKeyRef.current!;
    setJob(null);
    setSubmitting(true);
    try {
      let created: Job;
      if (mode === 'tts') {
        created = await apiRequest<Job>('/generate/tts', {
          method: 'POST',
          headers: { 'Idempotency-Key': idempotencyKey },
          body: JSON.stringify({ text, language, voice }),
        });
      } else {
        const body = new FormData();
        body.append('reference_audio', reference as File);
        body.append('reference_transcript', transcript);
        body.append('text', text);
        body.append('language', language);
        body.append('consent', String(consent));
        created = await apiRequest<Job>('/generate/clone', {
          method: 'POST',
          headers: { 'Idempotency-Key': idempotencyKey },
          body,
        }, CLONE_API_BASE);
      }
      setJob(created);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Generation could not be started.');
    } finally {
      setSubmitting(false);
    }
  };

  const retryStatus = () => {
    setStatusError('');
    if (!job || job.status === 'failed' || job.status === 'completed') {
      // A 404 is terminal from the UI's perspective. Reuse the same submission
      // key when the request is still unsettled; a terminal job gets a fresh
      // key inside generate(), so this cannot silently duplicate a finished job.
      void generate();
      return;
    }
    // Restart the same polling loop and abort any request that is stuck.
    setStatusRetry((value) => value + 1);
  };

  const title = mode === 'clone' ? 'Clone a voice. responsibly.' : 'Give your words a voice.';
  const modelName = capabilities?.model.name || 'MOSS-TTS-Nano';
  const isKokoro = capabilities?.model.engine === 'kokoro';
  const description = mode === 'clone'
    ? cloneUnavailable
      ? 'The cloning backend is unavailable. Kokoro provides built-in English voices only.'
      : 'Upload a reference recording or use your microphone. You control the source audio and confirm permission before generation.'
    : `Turn text into speech with ${modelName}. Real CPU inference, no paid API.`;

  return (
    <div>
      <section className="mb-8 flex flex-col justify-between gap-6 lg:flex-row lg:items-end">
        <div className="max-w-2xl">
          <a
            href="https://voice.eternalz.me/"
            target="_blank"
            rel="noreferrer"
            className="mb-3 block w-fit text-xs text-muted transition hover:text-white"
          >
            By <span className="font-semibold text-accent underline underline-offset-4">Waquar</span>, An <span className="font-semibold text-accent underline underline-offset-4">Eternalz</span> Project
          </a>
          <p className="eyebrow mb-3">FreeVoice / {mode === 'clone' ? 'Voice cloning' : 'Studio'}</p>
          <h1 className="text-4xl font-semibold tracking-[-0.055em] text-white sm:text-5xl lg:text-6xl">{title}</h1>
          <p className="mt-4 max-w-xl text-sm leading-6 text-muted sm:text-base">{description}</p>
        </div>
        <div className="flex shrink-0 items-center gap-2 text-xs text-muted">
          <span className="rounded-full border border-line px-3 py-1.5">{isKokoro ? '82M parameters' : '~100M parameters'}</span>
          <span className="rounded-full border border-line px-3 py-1.5">ONNX · CPU</span>
        </div>
      </section>

      <div className="mb-6 inline-flex rounded-xl border border-line bg-panel p-1" aria-label="Generation mode">
        <Link href="/tts" className={`rounded-lg px-4 py-2 text-sm transition ${mode === 'tts' ? 'bg-[#252b1d] text-accent' : 'text-muted hover:text-white'}`}>Text to speech</Link>
        <Link href="/clone" className={`rounded-lg px-4 py-2 text-sm transition ${mode === 'clone' ? 'bg-[#252b1d] text-accent' : 'text-muted hover:text-white'}`}>Voice cloning</Link>
      </div>

      {cloneUnavailable && (
        <div role="alert" className="mb-6 rounded-xl border border-amber-900/60 bg-amber-950/20 p-4 text-sm text-amber-100">
          <p className="font-medium">Voice cloning is temporarily unavailable.</p>
          <p className="mt-1 leading-5">Kokoro provides built-in English voices only. The dedicated cloning backend could not be reached; ordinary Kokoro TTS is still available.</p>
        </div>
      )}

      {catalogError && (
        <div role="alert" className="mb-6 flex flex-col gap-3 rounded-xl border border-red-900/60 bg-red-950/20 p-4 text-sm text-red-200 sm:flex-row sm:items-center sm:justify-between">
          <span>Backend unavailable: {catalogError}</span>
          <button type="button" className="btn-secondary !py-2" onClick={loadCatalog}>Retry connection</button>
        </div>
      )}
      {!modelReady && !catalogError && modelFailed && (
        <div role="alert" className="mb-6 rounded-xl border border-red-900/60 bg-red-950/20 p-4 text-sm text-red-200">
          <p className="font-medium">The model could not load.</p>
          <p className="mt-1 break-words leading-5">{capabilities?.model.error || 'The backend did not provide an error detail.'}</p>
          <p className="mt-2 text-xs leading-5 text-red-300">Restore access to the official weight repositories and restart the backend. Generation remains disabled.</p>
        </div>
      )}
      {!modelReady && !catalogError && !modelFailed && (
        <div className="mb-6 flex items-center gap-3 rounded-xl border border-[#494327] bg-[#1b190f] p-4 text-sm text-[#e4d9a7]">
          <span className="h-2 w-2 animate-pulse rounded-full bg-amber-400" />
          The model is loading or the backend is warming up. Generation will unlock when it is ready.
        </div>
      )}

      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_370px]">
        <div className="space-y-6">
          {mode === 'clone' && cloneAvailable && (
            <section className="panel p-5 sm:p-6">
              <div className="mb-5 flex items-start justify-between gap-4">
                <div>
                  <h2 className="text-lg font-semibold tracking-tight">Reference voice</h2>
                  <p className="mt-1 text-sm text-muted">The audio and transcript must describe the same speaker.</p>
                </div>
                <span className="rounded-md border border-line px-2 py-1 text-[10px] uppercase tracking-wider text-muted">step 01</span>
              </div>
              <ReferenceRecorder
                value={reference}
                previewValue={referencePreview}
                onChange={(file, preview) => {
                  setReference(file);
                  setReferencePreview(preview === undefined ? file : preview);
                }}
              />
              <div className="mt-5">
                <label className="label" htmlFor="reference-transcript">Reference transcript</label>
                <textarea id="reference-transcript" className="field min-h-24 resize-y" value={transcript} onChange={(event) => setTranscript(event.target.value)} maxLength={1000} placeholder="Type exactly what is said in the reference recording…" />
                <p className="mt-2 text-xs text-muted">Required. Keep it concise and accurate.</p>
              </div>
              <label className="mt-5 flex cursor-pointer items-start gap-3 rounded-xl border border-line bg-[#0d0f11] p-4">
                <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[#d6f96f]" checked={consent} onChange={(event) => setConsent(event.target.checked)} />
                <span className="text-sm leading-5 text-[#c5cbd0]">I own this voice or have explicit permission to clone it. I will not use it for deceptive impersonation.</span>
              </label>
            </section>
          )}

          <section className="panel p-5 sm:p-6">
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <h2 className="text-lg font-semibold tracking-tight">{mode === 'clone' ? 'Target text' : 'Text to speak'}</h2>
                <p className="mt-1 text-sm text-muted">{mode === 'clone' ? 'This is the new speech you want to generate.' : 'Up to 1,000 characters per generation.'}</p>
              </div>
              <span className="shrink-0 text-xs tabular-nums text-muted">{text.length}/1000</span>
            </div>
            <textarea
              className="field min-h-44 resize-y text-base leading-7 sm:min-h-52"
              value={text}
              onChange={(event) => setText(event.target.value)}
              maxLength={1000}
              placeholder={mode === 'clone' ? 'Enter the new words for this voice…' : 'Enter something worth hearing…'}
            />
            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              <div>
                <label className="label" htmlFor="language">Language</label>
                <select id="language" className="field" value={language} onChange={(event) => setLanguage(event.target.value)} disabled={!languages.length}>
                  {!languages.length && <option value="">Loading languages…</option>}
                  {languages.map((item) => <option key={item.code} value={item.code}>{item.name} ({item.code})</option>)}
                </select>
              </div>
              {mode === 'tts' ? (
                <div>
                  <label className="label" htmlFor="voice">Built-in voice</label>
                  <select id="voice" className="field" value={voice} onChange={(event) => setVoice(event.target.value)} disabled={!voices.length}>
                    {!voices.length && <option value="">Loading voices…</option>}
                    {voices.map((item) => <option key={item.voice} value={item.voice}>{item.voice}{item.language ? ` · ${item.language}` : ''}</option>)}
                  </select>
                </div>
              ) : (
                <div className="flex items-end">
                  <div className="rounded-xl border border-line bg-[#0d0f11] px-4 py-3 text-sm text-muted">Voice source<br /><span className="mt-1 block text-white">{reference ? 'Uploaded reference' : 'Not selected'}</span></div>
                </div>
              )}
            </div>
            <p className="mt-3 text-xs leading-5 text-muted">
              {isKokoro
                ? 'Kokoro built-in voices currently support English. Voice cloning uses the dedicated MOSS route.'
                : 'MOSS detects language from the text. The selector validates the requested language against the model card; Hindi is not supported.'}
            </p>
            {working ? (
              <div className="mt-6 flex items-center gap-3 rounded-xl border border-line bg-panel p-4" role="status" aria-live="polite" aria-busy="true">
                <span className="h-2 w-2 shrink-0 rounded-full bg-accent" aria-hidden="true" />
                <div>
                  <p className="text-sm font-semibold text-white">
                    {submitting
                      ? 'Starting generation…'
                      : job?.status === 'queued'
                        ? `Queued${job?.queue_position ? ` · position #${job.queue_position}` : ''}`
                        : 'Processing on CPU'}
                  </p>
                  <p className="mt-1 text-xs leading-5 text-muted">
                    {job ? 'Backend queue and timing values appear here when available.' : 'Waiting for the backend to accept your request…'}
                  </p>
                  {!job && (
                    <ProgressBar
                      value={null}
                      label={submitting ? 'Starting generation…' : 'Waiting for the CPU worker…'}
                      testId="generation-start-progress"
                    />
                  )}
                </div>
              </div>
            ) : (
              <button type="button" className="btn-primary mt-6 w-full sm:w-auto" disabled={!canGenerate} onClick={generate}>
                {mode === 'clone' ? 'Clone voice & generate' : 'Generate speech'}
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M5 12h14m-5-5 5 5-5 5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
              </button>
            )}
          </section>
        </div>

        <aside className="space-y-5 lg:sticky lg:top-28">
          <section className="panel p-5 sm:p-6">
            <div className="mb-5 flex items-center justify-between">
              <h2 className="text-lg font-semibold tracking-tight">Output</h2>
              <span className="text-[10px] uppercase tracking-[0.16em] text-muted">WAV</span>
            </div>
            {job && (
              <div className="mb-4">
                <JobStats job={job} submitting={submitting} queueWaitLimitSeconds={capabilities?.limits.max_queue_wait_seconds} />
              </div>
            )}
            {job?.status === 'completed' ? (
              job.audio_url ? <AudioPlayer job={job} /> : (
                <div role="alert" className="rounded-xl border border-amber-900/60 bg-amber-950/20 p-4 text-sm text-amber-100">
                  <p className="font-medium">The generated audio is no longer available.</p>
                  <p className="mt-2 leading-5">It may have passed its retention period. Your inputs are saved; start a new generation to create a fresh WAV.</p>
                  <button type="button" className="btn-secondary mt-4 !py-2" onClick={generate} disabled={submitting}>Generate again</button>
                </div>
              )
            ) : job?.status === 'failed' ? (
              <div role="alert" className="rounded-xl border border-red-900/60 bg-red-950/20 p-4 text-sm text-red-200">
                <p className="font-medium">Generation failed</p>
                <p className="mt-2 leading-5">{job.error || 'The model could not generate this request.'}</p>
                <button type="button" className="btn-secondary mt-4 !py-2" onClick={generate} disabled={submitting}>
                  Try again
                </button>
              </div>
            ) : !job && working ? (
              <div role="status" aria-live="polite" className="rounded-xl border border-line bg-[#0d0f11] p-5">
                <p className="text-sm font-medium text-white">Starting generation…</p>
                <p className="mt-2 text-xs leading-5 text-muted">Waiting for the backend to accept your request. Live stats will appear here.</p>
              </div>
            ) : !job ? (
              <div className="flex min-h-48 flex-col items-center justify-center rounded-xl border border-dashed border-[#343a40] px-5 text-center">
                <svg width="30" height="30" viewBox="0 0 24 24" fill="none" aria-hidden="true" className="mb-4 text-[#687079]"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10v4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg>
                <p className="text-sm font-medium text-[#c5cbd0]">Nothing generated yet</p>
                <p className="mt-2 text-xs leading-5 text-muted">Your preview, real job stats, and WAV download will appear here after a successful generation.</p>
              </div>
            ) : null}
            {statusError && (
              <div role="alert" className="mt-4 rounded-lg border border-amber-900/60 bg-amber-950/20 p-3 text-xs text-amber-100">
                <p className="break-words">{statusError}</p>
                <p className="mt-1 leading-5 text-amber-200/80">Your inputs are saved. Retry the status check without starting a duplicate job when one is still active.</p>
                <button type="button" className="mt-2 underline underline-offset-4" onClick={retryStatus}>
                  {job && (job.status === 'queued' || job.status === 'processing') ? 'Check status again' : 'Retry request'}
                </button>
              </div>
            )}
            {error && <p role="alert" className="mt-4 rounded-lg border border-red-900/60 bg-red-950/20 p-3 text-sm leading-5 text-red-200">{error}</p>}
          </section>
          <section className="rounded-2xl border border-line p-5">
            <p className="text-xs font-semibold uppercase tracking-[0.16em] text-muted">Private by design</p>
            <p className="mt-3 text-xs leading-5 text-muted">Reference audio is temporary. Generated files expire automatically. No account or paid inference provider is required.</p>
          </section>
        </aside>
      </div>
    </div>
  );
}
