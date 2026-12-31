import type { Job } from '@/lib/api';
import { formatBytes, formatDuration } from '@/lib/audio';
import { ProgressBar } from './ProgressBar';

function formatElapsed(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return 'Unavailable';
  if (value < 60) return `${value.toFixed(1)}s`;
  return formatDuration(value);
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-panel px-3 py-2">
      <dt className="text-[10px] uppercase tracking-[0.12em] text-muted">{label}</dt>
      <dd className="mt-1 text-sm font-semibold tabular-nums text-white">{value}</dd>
    </div>
  );
}

export function JobStats({ job, submitting = false, queueWaitLimitSeconds }: { job: Job; submitting?: boolean; queueWaitLimitSeconds?: number }) {
  const active = job.status === 'queued' || job.status === 'processing';
  const statusLabel = submitting
    ? 'Starting'
    : job.status === 'queued'
      ? 'Queued'
      : job.status === 'processing'
        ? 'Processing'
        : job.status === 'completed'
          ? 'Completed'
          : 'Failed';
  const statusClass = submitting
    ? 'border-[#494327] bg-[#1b190f] text-[#e4d9a7]'
    : job.status === 'completed'
      ? 'border-[#657044] bg-[#1b190f] text-accent'
      : job.status === 'failed'
        ? 'border-red-900/60 bg-red-950/20 text-red-200'
        : 'border-line bg-panel text-muted';
  const queueMessage = job.queue_ahead == null
    ? 'Queue position is unavailable from this backend.'
    : job.queue_ahead === 0
      ? 'Next in line for the single CPU worker.'
      : `${job.queue_ahead} job${job.queue_ahead === 1 ? '' : 's'} ahead of you. Your position updates automatically.`;
  const fallbackMessage = submitting
    ? 'Waiting for the backend to accept your request.'
    : job.status === 'queued'
      ? 'Waiting for the CPU worker.'
      : job.status === 'processing'
        ? 'Generating speech on the CPU worker.'
        : job.status === 'completed'
          ? 'Audio is ready to play or download.'
          : 'Generation failed. No audio was produced.';
  const progressMessage = job.progress_message || fallbackMessage;
  const rawPercent = job.status === 'completed' ? 100 : job.progress_percent;
  const progressValue = typeof rawPercent === 'number' && Number.isFinite(rawPercent)
    ? rawPercent
    : null;
  const showProgress = submitting || active || job.status === 'completed';

  return (
    <div
      className="rounded-xl border border-line bg-[#0d0f11] p-4"
      role="status"
      aria-live="polite"
      aria-busy={active || submitting}
      data-testid="job-stats"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-muted">Live backend stats</p>
          <p className="mt-1 text-sm font-semibold text-white">
            {job.mode === 'clone' ? 'Voice cloning' : 'Built-in voice · not cloning'}
          </p>
          <p className="mt-1 text-xs text-muted">
            {job.mode === 'clone' ? 'Reference audio' : job.voice || 'Voice source unavailable'}
          </p>
        </div>
        <span className={`shrink-0 rounded-full border px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider ${statusClass}`}>
          {statusLabel}
        </span>
      </div>

      <p className="mt-3 break-all text-[10px] leading-4 text-muted">
        Job ID <code className="ml-1 font-mono text-[#c5cbd0]">{job.job_id}</code>
      </p>

      {showProgress && <ProgressBar value={progressValue} label={progressMessage} testId="generation-progress" />}

      <dl className="mt-4 grid grid-cols-2 gap-2">
        <Stat label={job.status === 'queued' ? 'Waiting time' : 'Total elapsed'} value={formatElapsed(job.elapsed_seconds)} />
        {job.processing_seconds != null && (
          <Stat label="CPU processing" value={formatElapsed(job.processing_seconds)} />
        )}
        {job.status === 'queued' && (
          <Stat label="Queue position" value={job.queue_position ? `#${job.queue_position}` : 'Updating…'} />
        )}
        {job.status === 'queued' && (
          <Stat label="Jobs ahead" value={job.queue_ahead != null ? String(job.queue_ahead) : 'Updating…'} />
        )}
        {job.status === 'queued' && queueWaitLimitSeconds != null && (
          <Stat label="Queue wait limit" value={`${queueWaitLimitSeconds}s`} />
        )}
        {job.total_chunks != null && (
          <Stat
            label="Speech sections"
            value={`${job.completed_chunks ?? 0}/${job.total_chunks}`}
          />
        )}
        {job.status === 'completed' && job.audio_bytes != null && (
          <Stat label="WAV size" value={formatBytes(job.audio_bytes)} />
        )}
        {job.status === 'completed' && job.duration_seconds != null && (
          <Stat label="Audio duration" value={formatDuration(job.duration_seconds)} />
        )}
        {job.status === 'completed' && job.sample_rate != null && (
          <Stat label="Sample rate" value={`${(job.sample_rate / 1000).toFixed(1)} kHz`} />
        )}
      </dl>

      {submitting && (
        <p className="mt-4 text-xs leading-5 text-muted">No job ID is assumed until the backend accepts the request.</p>
      )}
      {!submitting && job.status === 'queued' && (
        <p className="mt-4 text-xs leading-5 text-muted">
          {queueMessage}{queueWaitLimitSeconds != null ? ` The server marks jobs failed after ${queueWaitLimitSeconds}s waiting.` : ''}
        </p>
      )}
      {!submitting && active && (
        <p className="mt-4 text-xs leading-5 text-muted">
          {typeof job.eta_seconds === 'number' && Number.isFinite(job.eta_seconds)
            ? `Estimated remaining time: ${formatDuration(Math.max(0, job.eta_seconds))}. This is a backend-supplied estimate.`
            : 'ETA unavailable; no reliable completion estimate was supplied by the backend.'}
        </p>
      )}
      {!submitting && job.status === 'processing' && job.total_chunks == null && (
        <p className="mt-4 text-xs leading-5 text-muted">
          The backend is working. A percentage will appear when it knows the speech sections.
        </p>
      )}
      {!submitting && job.status === 'completed' && (
        <p className="mt-4 text-xs leading-5 text-muted">Finished from the backend response. Play or download the WAV below.</p>
      )}
      {!submitting && job.status === 'failed' && (
        <p className="mt-4 text-xs leading-5 text-red-200">The backend returned a failed status. No audio was produced.</p>
      )}

      <p className="mt-4 border-t border-line pt-3 text-[10px] leading-4 text-muted">
        Real values from the job endpoint · active jobs refresh every 1.2 seconds
      </p>
    </div>
  );
}
