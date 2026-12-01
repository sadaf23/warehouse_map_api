# Warehouse Management API

Django REST Framework backend for the warehouse management take-home. It handles
authentication, roles, the 5×5 warehouse floor, load and unload operations,
shuttle status and the auditor dashboard.

The primary documentation (design, AI usage, test results) lives in the UI
repository: see its `README.md`, `DESIGN.md` and `AI_USAGE.md`.

## Runtime

- **Python 3.12 or 3.13** (developed and tested on 3.13.2). Django 5.2 LTS, DRF 3.16.
- SQLite locally, PostgreSQL when hosted.

## Local setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

export SQLITE_PATH=./db.sqlite3              # optional; defaults to ./db.sqlite3
export EVAL_ADMIN_USERNAME=demo_admin EVAL_ADMIN_PASSWORD='<12+ chars>'
export EVAL_AUDITOR_USERNAME=demo_auditor EVAL_AUDITOR_PASSWORD='<12+ chars>'
export EVAL_TECHNICIAN_USERNAME=demo_technician EVAL_TECHNICIAN_PASSWORD='<12+ chars>'

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

`GET /health/` returns `{"status": "ok"}` without authentication once the DB is ready.

### Commands

| Command | Effect |
| --- | --- |
| `migrate` | Creates the schema **and the fixed 25-location grid** (data migration `warehouse/0002`). |
| `seed_demo` | Idempotent. Creates or updates the three demo accounts from the `EVAL_*` variables (role, password and active flag are reset each run; a missing password skips that account with a warning). Creates the shuttle if missing. Adds 9 sample pallets **only if the database has never had a pallet**. Fills sample history for the 6 days before today only where no row exists. It never deletes data. |
| `reset_demo --confirm <sqlite path>` | **Destructive and separate.** Wipes pallets, movements, history and the shuttle, then re-seeds. It refuses to run unless the DB is SQLite and `--confirm` equals the active DB file path. User accounts are kept. |
| `test` | Runs the API test suite (`python manage.py test`). |

`evaluation.json` runs `seed_demo` after migrations, sets CORS for the evaluator's UI URL, and uses `/health/` as the readiness path.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file (used when `DATABASE_URL` is unset). |
| `DATABASE_URL` | — | Postgres URL for hosting; overrides SQLite. |
| `DJANGO_SECRET_KEY` | dev key | **Required** when `DATABASE_URL` is set (startup fails otherwise). |
| `DJANGO_DEBUG` | `0` | Debug mode. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma separated. |
| `CORS_ALLOWED_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173` | Comma separated UI origins. |
| `CORS_ALLOW_LOCALHOST` | `0` | `1` allows any `http://localhost:*` / `127.0.0.1:*` origin (local evaluation only). |
| `DJANGO_SECURE_PROXY` | `0` | `1` behind an HTTPS proxy: trusts `X-Forwarded-Proto` and redirects to HTTPS. |
| `LOGIN_THROTTLE_RATE` | `60/min` | Login attempts per client IP. |
| `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_{USERNAME,PASSWORD}` | — | Demo accounts for `seed_demo`. |

## API overview

All endpoints except login and health need `Authorization: Token <token>`.

| Method & path | Roles | Notes |
| --- | --- | --- |
| `POST /api/auth/login/` | public | `{username, password}` → `{token, user}`; throttled. |
| `POST /api/auth/logout/` | any | Deletes the user's token. |
| `GET /api/auth/me/` | any | Current user. |
| `GET /api/locations/`, `GET /api/locations/<code>/` | any | Map with pallets and summary counts. |
| `GET /api/pallets/?status=stored\|unloaded\|all&q=` | any | Pallet search. |
| `GET /api/shuttle/` | any | Shuttle record. |
| `POST /api/operations/load/` | technician, admin | `{pallet_number, barcode, product_name, quantity, destination}`. |
| `POST /api/operations/unload/` | technician, admin | `{location, pallet_id?}`. |
| `GET /api/dashboard/` | auditor, admin | Counts, 7-day history, products, inventory, movements. |
| `GET /api/movements/?limit=` | auditor, admin | Audit log. |
| `GET/POST /api/users/` | admin | List or create (auditor/technician roles). |
| `PATCH /api/users/<id>/` | admin | `{role?, is_active?}`. |
| `POST /api/users/<id>/set-password/` | admin | `{password}`; revokes the user's sessions. |

Errors: `400` validation (`{field: [msg]}`), `401` unauthenticated, `403` wrong
role, `409` state conflict (`{detail, code, field?}`), e.g. location occupied or stale pallet.

## Local vs hosted

| | Local evaluation | Hosted |
| --- | --- | --- |
| Database | SQLite at `SQLITE_PATH` | Postgres via `DATABASE_URL` (Neon free tier) |
| Server | `runserver` | `gunicorn` on Render free web service (`render.yaml`) |
| Concurrency guard | Partial unique constraints (SQLite ignores `select_for_update`) | Same constraints plus row locks via `select_for_update` |
| Cold start | none | Render free instances sleep after ~15 min idle; the first request can take ~30–60 s |

Deployment: create a Neon database, then a Render Blueprint from this repository.
Set `DATABASE_URL`, `DJANGO_ALLOWED_HOSTS` (the Render host name),
`CORS_ALLOWED_ORIGINS` (the UI's HTTPS origin) and the three demo passwords in
the dashboard. The start command runs `migrate` and `seed_demo` (both idempotent) before gunicorn.
