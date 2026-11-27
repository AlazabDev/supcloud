# SupCloud release validation — 2026-10-25

## Implemented
- Single active `supcloud/` Python package and compatible Flask/Jinja routes.
- Fresh-install entrypoint: `scripts/install_fresh.sh`; no previous application directory needed.
- Installer changes: switches to the deployed application directory before invoking Python; noninteractive secure administrator initialization; Python dependency check; compile check; HTTP smoke and 30 existing unit tests after deployment.
- Environment template extended for control-plane management and log-drain settings.
- UI smoke: `/login` returns HTML, `/connections` redirects when anonymous, unknown URL and the unsupported `/api/session/properties` return 404 instead of 500.

## Executed in this sandbox
- `python -m unittest discover -s tests -q`: 30 tests passing.
- `bash -n scripts/*.sh az.sh`: passing.
- `python -m compileall -q supcloud scripts/smoke_test.py`: passing.

## Not verified in sandbox
- Integration test with PostgreSQL, Supabase Management API or actual systemd/Nginx installation.
- HTTP smoke requires production Python dependencies which are provisioned by the installer; unavailable in current sandbox.
- DNS/TLS issuance and live public interface require execution on the target host.
