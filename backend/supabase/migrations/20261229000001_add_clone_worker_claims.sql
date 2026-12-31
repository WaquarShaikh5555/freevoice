-- Atomic durable claims and liveness for the continuous clone worker.
-- The service role is the only role allowed to execute these operations.
ALTER TABLE public.freevoice_clone_jobs
  ADD COLUMN IF NOT EXISTS claim_token text,
  ADD COLUMN IF NOT EXISTS claim_expires_at timestamptz;

CREATE INDEX IF NOT EXISTS freevoice_clone_jobs_claim_idx
  ON public.freevoice_clone_jobs (status, claim_expires_at, created_at);

CREATE TABLE IF NOT EXISTS public.freevoice_clone_worker_status (
  id text PRIMARY KEY,
  heartbeat_at double precision NOT NULL,
  state text NOT NULL,
  model_ready boolean NOT NULL DEFAULT false,
  error text,
  updated_at double precision NOT NULL
);

ALTER TABLE public.freevoice_clone_worker_status ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.freevoice_clone_worker_status FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.freevoice_clone_worker_status TO service_role;

CREATE OR REPLACE FUNCTION public.claim_freevoice_clone_job(
  p_worker_token text,
  p_lease_seconds integer,
  p_now double precision
)
RETURNS SETOF public.freevoice_clone_jobs
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
  v_row public.freevoice_clone_jobs%ROWTYPE;
BEGIN
  IF p_worker_token IS NULL OR btrim(p_worker_token) = '' THEN
    RAISE EXCEPTION 'worker token is required';
  END IF;
  IF p_lease_seconds < 60 THEN
    RAISE EXCEPTION 'claim lease must be at least 60 seconds';
  END IF;

  SELECT * INTO v_row
  FROM public.freevoice_clone_jobs
  WHERE status IN ('queued', 'processing')
    AND (
      (
        status = 'queued'
        AND (
          claim_token IS NULL
          OR claim_expires_at IS NULL
          OR claim_expires_at <= to_timestamp(p_now)
        )
      )
      OR
      (
        status = 'processing'
        AND (
          (
            claim_expires_at IS NOT NULL
            AND claim_expires_at <= to_timestamp(p_now)
          )
          OR
          (
            claim_expires_at IS NULL
            AND (
              started_at IS NULL
              OR started_at <= p_now - p_lease_seconds
            )
          )
        )
      )
    )
  ORDER BY created_at ASC
  FOR UPDATE SKIP LOCKED
  LIMIT 1;

  IF NOT FOUND THEN
    RETURN;
  END IF;

  UPDATE public.freevoice_clone_jobs
  SET status = 'processing',
      started_at = p_now,
      finished_at = NULL,
      error = NULL,
      claim_token = p_worker_token,
      claim_expires_at = to_timestamp(p_now + p_lease_seconds),
      progress_stage = 'preparing',
      progress_message = 'Starting speech generation.',
      progress_percent = 0,
      current_chunk = 0,
      total_chunks = NULL,
      completed_chunks = 0,
      updated_at = p_now
  WHERE id = v_row.id
  RETURNING * INTO v_row;

  RETURN NEXT v_row;
END;
$$;

REVOKE ALL ON FUNCTION public.claim_freevoice_clone_job(text, integer, double precision)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_freevoice_clone_job(text, integer, double precision)
  TO service_role;
