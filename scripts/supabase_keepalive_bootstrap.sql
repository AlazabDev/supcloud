-- SupCloud safe database probes.
-- Run once in each project only when you choose the REST Table / RPC probes.

CREATE TABLE IF NOT EXISTS public.supcloud_keepalive (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    marker TEXT NOT NULL DEFAULT 'supcloud'
);

INSERT INTO public.supcloud_keepalive(id, marker)
VALUES (1, 'supcloud')
ON CONFLICT (id) DO UPDATE SET marker = EXCLUDED.marker;

ALTER TABLE public.supcloud_keepalive ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS supcloud_keepalive_read ON public.supcloud_keepalive;
CREATE POLICY supcloud_keepalive_read
ON public.supcloud_keepalive
FOR SELECT TO anon, authenticated
USING (id = 1);
GRANT SELECT ON TABLE public.supcloud_keepalive TO anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
ON TABLE public.supcloud_keepalive FROM anon, authenticated;

-- Optional RPC probe: DB-backed, read-only and side-effect free.
CREATE OR REPLACE FUNCTION public.supcloud_health()
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
  SELECT jsonb_build_object('ok', true, 'marker', marker)
  FROM public.supcloud_keepalive
  WHERE id = 1;
$$;
GRANT EXECUTE ON FUNCTION public.supcloud_health() TO anon, authenticated;
