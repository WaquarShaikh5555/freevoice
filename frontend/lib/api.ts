// Browser requests must stay same-origin. Local Next.js rewrites and the
// Cloudflare Pages Function proxy /api to the backend on the server.
export const API_BASE = '/api';

export function apiUrl(path: string): string {
  return `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
}

export async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(apiUrl(path), {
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
    throw new Error(detail);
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
  error?: string | null;
  audio_url?: string | null;
  duration_seconds?: number | null;
  sample_rate?: number | null;
};
export type Capabilities = {
  model: { name: string; inference: string; state: string; ready: boolean; error?: string | null };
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
  queue: { queued: number; processing: number; max_queue: number };
};
