# SupCloud — restore from user supplied archive (2026-10-25)

## Included and retained
- `.env`: original values (including identifiers, database URL, session encryption and service tokens); duplicate declarations retained.
- `backup/*.txt`: original export/report contents.
- `data/supcloud.db`: original SQLite file. This is **not** a PostgreSQL backup.
- Full unified Flask application, templates, CLI, worker, migrations, Nginx/systemd and tests.

## One-command provisioning on Ubuntu 24.04 (as root)
`bash scripts/install_fresh.sh`

## Validation
`bash /var/www/apps/supcloud/scripts/verify_deployment.sh`

## Data limitation
The source archive did not include a SQL/PG dump of the production database, and `.env` alone does not restore Supabase account and project records. The SQLite file is included unmodified; inspect whether it contains useful legacy data before choosing an import path. Do not assume the original PostgreSQL rows can be recreated.

## Handling secrets
This archive contains the user's original secret values in plaintext, exactly as supplied. Handle the ZIP as a credential-bearing artifact. The installer writes the original `.env` into `/etc/supcloud/supcloud.env` as mode 0640 (root:supcloud).
