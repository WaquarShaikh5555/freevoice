// Browser requests must stay same-origin. Local Next.js rewrites and the
// Cloudflare Pages Function proxy /api to the backend on the server.
export const API_BASE = '/api';
// Kokoro handles built-in TTS. The dedicated same-origin route is used only
// for the MOSS cloning backend, including its job and audio endpoints.
export const CLONE_API_BASE = '/api/moss';

export function apiUrl(path: string, base: string = API_BASE): string {
  return `${base.replace(/\/$/, '')}${path.startsWith('/') ? path : `/${path}`}`;
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export async function apiRequest<T>(path: string, init?: RequestInit, base: string = API_BASE): Promise<T> {
  const response = await fetch(apiUrl(path, base), {
    ...init,
    headers: init?.body instanceof FormData
      ? init.headers
      : { 'Content-Type': 'application/json', ...init?.headers },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const rawDetail = data?.detail;
    const detail = typeof rawDetail === 'string'
      ? rawDetail
      : Array.isArray(rawDetail)
        ? rawDetail.map((item: { msg?: string }) => item.msg || 'Invalid request').join('; ')
        : `Request failed (${response.status})`;
    throw new ApiError(detail, response.status);
  }
  return data as T;
}

export type Language = { code: string; name: string };
export type Voice = { voice: string; language?: string | null; description?: string | null };
export type Job = {
  job_id: string;
  status: 'queued' | 'processing' | 'completed' | 'failed';
  mode: 'tts' | 'clone';
  language?: string | null;
  voice?: string | null;
  created_at?: number;
  started_at?: number | null;
  finished_at?: number | null;
  error?: string | null;
  audio_url?: string | null;
  duration_seconds?: number | null;
  sample_rate?: number | null;
  queue_position?: number | null;
  queue_ahead?: number | null;
  elapsed_seconds?: number | null;
  processing_seconds?: number | null;
  // Only populated when the backend supplies a real estimate. FreeVoice does
  // not invent an ETA from an indeterminate progress bar.
  eta_seconds?: number | null;
  audio_bytes?: number | null;
  progress_stage?: 'queued' | 'preparing' | 'synthesizing' | 'saving' | 'completed' | 'failed' | string;
  progress_message?: string | null;
  progress_percent?: number | null;
  current_chunk?: number | null;
  total_chunks?: number | null;
  completed_chunks?: number | null;
};
export type Capabilities = {
  model: { name: string; inference: string; engine?: 'moss' | 'kokoro'; state: string; ready: boolean; clone_worker_ready?: boolean; error?: string | null };
  languages: Language[];
  language_detection: string;
  audio_formats: string[];
  modes: string[];
  voices: Voice[];
  limits: Record<string, number>;
};
export type Health = {
  status: string;
  model_ready: boolean;
  model_state: string;
  model_error?: string | null;
  clone_worker_ready?: boolean | null;
  queue: { queued: number; processing: number; max_queue: number };
};
