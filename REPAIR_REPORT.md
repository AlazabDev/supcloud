# SupCloud — Source Repair and Review

## Verified source defects
- The uploaded archive contained a nested `supcloud/supcloud` package whose `web.py` defined the newer `/connections` routes, while `app.py` imports the outer `supcloud.web`. The templates referred to routes absent from the outer module.
- Likewise, the updated shell utilities were nested under `scripts/scripts`, whereas `az.sh` and the service configuration refer to `scripts/`.

## Applied changes
- Promoted the nested Python modules into the production import path `supcloud/` and merged the updated shell scripts into `scripts/`.
- Removed duplicate nested directories from the deliverable.
- Added a regression test for missing template endpoints.
- Added skip-navigation, focus-visible styling, and reduced-motion support for keyboard accessibility.
- Removed `rsync --delete` from the deployment script to avoid deleting unknown production files; preserved `.env.*` files.

## Deployment requirements
1. Back up production application code and PostgreSQL database before replacing files.
2. Install packages from `requirements.lock`, load the existing `/etc/supcloud/supcloud.env`, and run `python -m supcloud.cli migrate` with the production user.
3. Run `python -m unittest discover -s tests -v`, validate routes and `nginx -t` before restarting.
4. Restart web and worker after successful checks; validate `/healthz`, login, `/connections`, `/projects`, and the new fleet API while authenticated.

**Important:** The uploaded project includes `.env` and SQLite backup data. These are intentionally excluded from the distribution archive. This is a source-code repair, not evidence that deployment and database migrations have succeeded on the live server.

## Upgrade helper
`sudo bash scripts/upgrade_repaired.sh` works when the repaired release is extracted outside `/var/www/apps/supcloud`. It backs up code, runs unit tests, checks Flask endpoints, applies migrations and restarts services. It is not a full transactional rollback of PostgreSQL migrations; a database snapshot should be taken separately before deployment.
