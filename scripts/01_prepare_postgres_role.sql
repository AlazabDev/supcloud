-- SupCloud PostgreSQL role bootstrap.
-- Password rotation/synchronization is handled by deploy.sh.
SET password_encryption = 'scram-sha-256';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'supcloud') THEN
        CREATE ROLE supcloud LOGIN;
    ELSE
        ALTER ROLE supcloud WITH LOGIN;
    END IF;
END
$$;
