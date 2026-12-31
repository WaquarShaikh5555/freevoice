-- Private durable journal for temporary FreeVoice clone jobs.
-- The backend uses a service-role key. RLS is enabled and no public policies
-- are intentionally created; browsers never receive this credential.
CREATE TABLE IF NOT EXISTS public.freevoice_clone_jobs (
  id text PRIMARY KEY,
  client_ip text NOT NULL,
  created_at double precision NOT NULL,
  started_at double precision,
  finished_at double precision,
  status text NOT NULL CHECK (status IN ('queued', 'processing', 'completed', 'failed')),
  language text,
  voice text,
  error text,
  audio_bytes bigint,
  duration_seconds double precision,
  sample_rate integer,
  progress_stage text NOT NULL DEFAULT 'queued',
  progress_message text NOT NULL DEFAULT 'Waiting for the CPU worker.',
  progress_percent double precision,
  current_chunk integer,
  total_chunks integer,
  completed_chunks integer,
  idempotency_key text,
  request_fingerprint text,
  target_text text,
  reference_transcript text,
  reference_sha256 text,
  reference_audio text,
  audio_data text,
  updated_at double precision NOT NULL,
  expires_at timestamptz NOT NULL
);

ALTER TABLE public.freevoice_clone_jobs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.freevoice_clone_jobs FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.freevoice_clone_jobs TO service_role;

CREATE UNIQUE INDEX IF NOT EXISTS freevoice_clone_jobs_idempotency_idx
  ON public.freevoice_clone_jobs (client_ip, idempotency_key)
  WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS freevoice_clone_jobs_active_idx
  ON public.freevoice_clone_jobs (status, created_at);
CREATE INDEX IF NOT EXISTS freevoice_clone_jobs_expiry_idx
  ON public.freevoice_clone_jobs (expires_at);
