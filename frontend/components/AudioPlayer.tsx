'use client';

import { useEffect, useMemo, useState } from 'react';
import { API_BASE, CLONE_API_BASE, apiUrl, type Job } from '@/lib/api';
import { formatDuration } from '@/lib/audio';

export function AudioPlayer({ job }: { job: Job }) {
  const [audioError, setAudioError] = useState(false);
  const src = useMemo(() => {
    if (!job.audio_url) return '';
    if (job.audio_url.startsWith('http')) return job.audio_url;
    return apiUrl(job.audio_url, job.mode === 'clone' ? CLONE_API_BASE : API_BASE);
  }, [job.audio_url, job.mode]);

  useEffect(() => setAudioError(false), [src]);

  if (!src) return null;
  return (
    <div className="rounded-2xl border border-[#343b2b] bg-[#14180f] p-4 sm:p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-white">Your speech is ready</p>
          <p className="mt-1 text-xs text-[#aab79a]">
            Generated WAV{job.sample_rate ? ` · ${(job.sample_rate / 1000).toFixed(0)} kHz` : ''}
            {job.duration_seconds ? ` · ${formatDuration(job.duration_seconds)}` : ''}
          </p>
        </div>
        <a className="btn-primary !py-2.5" href={src} download={`freevoice-${job.job_id}.wav`}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 19h14" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
          Download WAV
        </a>
      </div>
      {audioError ? (
        <p className="rounded-lg border border-red-900/60 bg-red-950/20 p-3 text-sm text-red-200">The audio could not be played. Try downloading it again or regenerate.</p>
      ) : (
        <audio className="h-12 w-full" controls preload="auto" src={src} onError={() => setAudioError(true)}>
          Your browser does not support audio playback.
        </audio>
      )}
    </div>
  );
}
