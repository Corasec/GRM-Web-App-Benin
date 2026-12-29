# Deploying GRM / eMGP on the VM (Docker)

Production runs as Docker containers on a VM: **Django (gunicorn) + Celery worker + Celery beat + PostgreSQL + Redis + nginx**. HTTPS is handled **before** the VM by the domain provider, which forwards the traffic to nginx on port 80. (Vercel is only used for demos: see `DEPLOY_VERCEL.md`.)

```
Internet ──HTTPS──> domain provider ──HTTP──> VM:80 nginx ──> django-app:9000 (gunicorn)
                                                   ├─ /static/  (collected files)
                                                   └─ /media/   (photos, APKs)
                         celery-worker  celery-beat  ──> redis, db (PostgreSQL)
```

Issue attachments are never served directly (`/media/attachments/` answers 404): Django checks the
access (dashboard permissions, or the signed link the API gives to the mobile app) then nginx sends
the file from its internal `/protected-media/` location (`X-Accel-Redirect`,
`ATTACHMENTS_ACCEL_PREFIX` set in `docker-compose.yaml`). Updating the stack therefore means
updating both `docker-compose.yaml` and `nginx/default.conf` on the VM.

---

## 1. Build and push the image (your machine)

```bash
cd GRM-Web-App-Benin/src
docker build -t cosobenin/grm-app:v.2.3.5 .
docker push cosobenin/grm-app:v.2.3.5
```

Use a new tag for every release (never overwrite a tag): it makes rollbacks a one-line change.
Tags so far: `v.1.0.8`, `v.2.0.0` (before the field audit), **`v.2.1.1`** (field deployment, November 2026:
committee routing, escalation, deadlines, Excel imports, password change, GRM configuration page, test
data purge), **`v.2.1.2`** (3 December 2026: deadlines checked every 5 minutes, no "head member" banner,
village list of the mobile location step fixed), **`v.2.1.3`** (same day: mobile app self-update, dashboard
*Mobile app* page, public link `/app/emgp.apk`; needs the new `nginx/default.conf`), **`v.2.1.4`**
(4 December 2026: app version of every mobile account recorded, outdated versions refused once a
mandatory release exists, Excel export of the accounts to follow up per department), **`v.2.2.0`**
(December 2026: supervisor role, sensitive issues hidden with logged reveal, protected attachments (needs
the new `docker-compose.yaml` and `nginx/default.conf`), issue list rebuilt with full-text search, single
home page and follow-up statistics, logged Excel exports, message log with simulation mode by default
(`MESSAGING_MODE`, replaces `TWILIO_DEBUG_MODE`), phone numbers normalised (`fix_phone_numbers`), detailed
history of each issue with files linked to their step, account activity, committee deadlines and statuses
in *GRM configuration* (the *Settings* page is removed), reminders and deadlines sent to the mobile app,
CouchDB code removed, application run as the non-root user `app`)., **`v.2.3.0`** (December 2026: follow-up
statistics, dashboard fixes, **training area**: fictitious branch with its own committees and field staff,
excluded from every figure, list and export, messages always simulated, page *Training area* to create it,
manage its accounts (common password for a session), its issues and files, create example issues and
purge it; command `setup_training_area [--samples]`; migrations `authentication 0032`, `issues 0046`)., **`v.2.3.1`**
(December 2026: issues sent from the mobile app numbered, anonymised and assigned on reception (creation
message to the citizen now sent), "Awaiting assignment" instead of an empty number, mobile synchronisation
made safe (issue sent again answered with the existing one when the app asks for it, a new step or file
marks the issue changed), same status steps on the mobile API as on the dashboard, committee receiving an
issue back gets its own processing time, manual reassignment reserved to the GRM owner, duplicated
"status bottlenecks" periodic tasks removed; migration `dashboard 0006`)., **`v.2.3.2`** (December 2026: issues sent
from the mobile app without intake date or contact no longer refused (received now, not contacted
directly), location details shown on the issue page and returned to the mobile app), **`v.2.3.3`** (December 2026: command `remove_duplicate_steps` to remove
the steps and history events saved several times by the mobile app; dry run by default, `--apply`), **`v.2.3.4`** (December 2026: no response kept in a
browser, proxy or phone cache; a step or file added or deleted from anywhere marks its issue as changed;
`/issues/sync/` for the mobile app to synchronise in one request, existing routes unchanged), **`v.2.3.5`** (December 2026: Android version and phone model of each
mobile account recorded with the app version, shown on the *Mobile app* page and in its Excel export;
migration `authentication 0033`).
`v.2.0.0` and the first `v.2.1.0` contained local files (spreadsheets, media) and must be deleted
from Docker Hub; `src/.dockerignore` now keeps local data out of the image.
Put the tag of the release in `GRM_IMAGE` (`.env` on the VM).

**Before every push, check that no local data is in the image** (the Docker Hub repository is public):

```bash
docker run --rm --entrypoint sh cosobenin/grm-app:v.2.3.5 -c \
  'cd /usr/appserver; find . -name "*.xlsx" -not -path "*/site-packages/*"; ls media attachments 2>/dev/null'
# must print nothing
```

---

## 2. Prepare the VM (first time)

Requirements: Docker Engine with the `docker compose` plugin, port 80 reachable by the domain provider.

> **COSO VM** (`cosowebapp1`, user `coso`): deployment folder **`~/docker-app/`**, Docker commands run
> with `sudo`. Layout:
>
> ```
> ~/docker-app/
> ├── docker-compose.yaml          # from docker/app/docker-compose.yaml
> ├── .env                         # from docker/app/.env.example, filled (never committed)
> ├── nginx/default.conf           # from docker/app/nginx/default.conf
> └── docker-compose.yaml_25112026 # old compose (project "docker-app"), kept for reference
> ```
>
> Compose project name: `grm` (containers `grm-*`, volumes `grm_pg_data`, `grm_media`, `grm_static`).
> First deployment of this stack: 25 November 2026, image `v.2.1.1`.
> Avoid `$` in `.env` values (passwords): Compose reads `$name` as a variable and cuts the value.

Copy these files from the repository to the deployment folder of the VM (`~/docker-app/` on the COSO VM):

| Repository file | On the VM |
|---|---|
| `docker/app/docker-compose.yaml` | `~/docker-app/docker-compose.yaml` |
| `docker/app/nginx/default.conf` | `~/docker-app/nginx/default.conf` |
| `docker/app/.env.example` | `~/docker-app/.env` (then edit it) |

```bash
scp docker/app/docker-compose.yaml        coso@<vm>:~/docker-app/
scp docker/app/nginx/default.conf         coso@<vm>:~/docker-app/nginx/
scp docker/app/.env.example               coso@<vm>:~/docker-app/.env
```

Edit `~/docker-app/.env` (every variable is commented in the file). At least:

- `GRM_IMAGE` — the tag pushed in step 1;
- `SECRET_KEY` — generate one: `sudo docker run --rm python:3.12-slim python -c "import secrets; print(secrets.token_urlsafe(50))"`;
- `POSTGRES_PASSWORD` **and the same password** in `DATABASE_URL` (`postgres://grm:<password>@db:5432/grm`);
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` — the public domain (`mgp.coso.gouv.bj`, `https://mgp.coso.gouv.bj`);
- `BEHIND_HTTPS_PROXY=True` (the domain provider does HTTPS);
- email and SMS settings only when sending is budgeted: without `MESSAGING_MODE=live` nothing is sent (simulation, every message is recorded in the message log). See `docs/notifications.md`.

If the domain name is not `mgp.coso.gouv.bj`, change `server_name` in `nginx/default.conf`.

Redis (Celery broker) asks the host to allow memory overcommit, otherwise it logs a warning at
start and a background save may fail under memory pressure. Once per VM:

```bash
echo 'vm.overcommit_memory = 1' | sudo tee /etc/sysctl.d/99-redis.conf
sudo sysctl --system
```

---

### 2.1 Replacing an older deployment (start from an empty database)

The new stack has its own PostgreSQL container and volumes (`grm_pg_data`, `grm_media`, `grm_static`):
it never reuses an older database. To start clean on a VM that ran an older version:

```bash
# 1. Inventory: containers, volumes and where the old database lives (container or PostgreSQL on the host)
sudo docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Ports}}'
sudo docker volume ls
grep -h DATABASE_URL /path/to/old/deployment/*.env 2>/dev/null   # host and database name, if any

# 2. Backup before deleting (keep the files off the VM)
#    old database in a container:
sudo docker exec <old-postgres-container> pg_dump -U <user> <database> | gzip > old-db-$(date +%F).sql.gz
#    old database on the host:
sudo -u postgres pg_dump <database> | gzip > old-db-$(date +%F).sql.gz
#    old uploads, if a media folder or volume exists:
tar czf old-media-$(date +%F).tar.gz -C /path/to/old/media .

# 3. Stop the old stack and free port 80 (old nginx / certbot containers included)
cd /path/to/old/deployment && sudo docker compose down
#    if the new docker-compose.yaml already replaced the old one in that folder, "down" finds nothing
#    (the new file is project "grm"): use the old file and the old project name (folder name), e.g. on COSO:
sudo docker compose -f docker-compose.yaml_25112026 -p docker-app down
sudo docker ps          # nothing of the old stack must remain

# 4. Delete the old data
#    old database in a container: remove its containers and volumes (in the OLD folder only)
cd /path/to/old/deployment && sudo docker compose down -v
#    old database on the host: drop it (the new stack does not use the host PostgreSQL)
sudo -u postgres psql -c 'DROP DATABASE <database>;'

# 5. If the new stack was already started once (test run), drop its volumes too
cd ~/docker-app && sudo docker compose down -v
```

Then start the new stack (step 3): the database is created empty and the migrations run automatically.

- `POSTGRES_USER` / `POSTGRES_PASSWORD` are only applied when the `grm_pg_data` volume is created. To
  change them later, either change them inside PostgreSQL or drop the volume (`docker compose down -v`,
  which deletes the data).
- Remove the images of the old version once everything works: `docker image prune -a`.

## 3. Start

```bash
cd ~/docker-app
sudo docker compose pull
sudo docker compose up -d --wait   # returns once everything is started (first start: ~1 min)
sudo docker compose ps             # every service "running", db and django-app "healthy"
```

**Migrations and static files are automatic.** At each start the `django-app` container runs `migrate`, then `collectstatic`, then starts gunicorn (`src/run.sh serve`). Nothing to run by hand, also after an update.

**Start order** (enforced by `depends_on` + health checks in the compose file):

1. `db` (healthy when PostgreSQL accepts connections) and `redis`;
2. `django-app`: migrations + static files, then gunicorn. It is *healthy* once gunicorn listens on port 9000, i.e. after the migrations;
3. `celery-worker`, `celery-beat` and `nginx`, only once `django-app` is healthy (Celery needs the migrated tables, nginx needs gunicorn and the collected static files).

If `django-app` never becomes healthy, read `docker compose logs django-app` (usually a wrong `DATABASE_URL` / password).

### Scheduled jobs: automatic

Nothing to configure, no crontab, nothing to tick in the admin. When `celery-beat` starts it registers the schedules in the database (*Periodic tasks* in the admin) and `celery-worker` runs them:

| Job | Every |
|---|---|
| `check_issues` — internal code, anonymisation, automatic assignment | 5 min |
| `escalate_issues` — escalations to the next committee | 5 min |
| `mark_issues_to_be_escalated` — committee deadlines (working days) | day |
| `reassign_issues_to_appeal` | hour |
| dashboard statistics (region performance, status bottlenecks) | 30 min to daily |

Check that they are registered and running:

```bash
sudo docker compose logs --tail=50 celery-beat      # "beat: Starting..." then, after 5 min, "Sending due task check issues ..."
sudo docker compose logs --tail=50 celery-worker    # "Task grm.tasks.check_issues[...] succeeded"
```

The first jobs run 5 minutes after the start: an issue reported from the app is assigned to its committee within 5 minutes.

(The Vercel cron `_cron/check-issues` is only for the demo deployment: not used here.)

---

## 4. First start of the application

### 4.1 Create the administrator

The setup wizard is only open to a user flagged **GRM owner**; user management needs **GRM manager**; the Django admin and revealing complainant contacts need **superuser**. One command creates this user with the three roles (the password is asked twice):

```bash
sudo docker compose exec django-app ./run.sh django create_grm_owner --email admin@mgp.bj --first-name Admin --last-name MGP
```

Running it again on an existing email upgrades that user (and optionally resets the password).

> Until the wizard is finished, **only this user can log in to the dashboard**; other dashboard pages answer 404. A user without the *GRM owner* flag gets "Login is not allowed until the customization wizard is completed".

### 4.2 Configure the application (setup wizard)

1. Open `https://<domain>/` and log in with the administrator **email** and password: you land on the wizard.
2. Card **"Import from Excel"** → choose `config-coso/import_configuration_coso.xlsx` → *Import*. Every step is filled (levels, 952 regions, committees and deadlines, types and categories, age groups, components).
3. You land on the **Summary**: review it, then **Save and Finish**. The dashboard opens for everybody.
   With image `v.2.1.1`, the browser may show a 404 on `/wizard/` right after *Save and Finish*: the setup
   is saved, open `https://<domain>/diagnostics/`. (Fixed in the next image: `/wizard/` then leads to the
   dashboard.)

The same import from the command line (copy the file into the container first):

```bash
sudo docker compose cp import_configuration_coso.xlsx django-app:/tmp/
sudo docker compose exec django-app ./run.sh django import_configuration /tmp/import_configuration_coso.xlsx
```

then finish the wizard summary in the browser. File format: `docs/excel-import.md`.

### 4.3 Create the mobile accounts

Dashboard → **User Management → "Import accounts from Excel"** → `config-coso/import_comptes_coso.xlsx`, and type the **initial password** given to every account (at least 8 characters with letters and digits). Or:

```bash
sudo docker compose cp import_comptes_coso.xlsx django-app:/tmp/
sudo docker compose exec django-app ./run.sh django import_accounts /tmp/import_comptes_coso.xlsx   # asks the password
```

Result: 876 committee accounts (CCGP per village, CLGP per commune, national committee) and 110 field staff accounts (FC, SC) with their villages. Login identifier = email (`ccgp.<village>@mgp.bj`, `clgp.<commune>@mgp.bj`, `cnational@mgp.bj`, `fc|sc.<prénom>.<nom>@mgp.bj`).

**Passwords afterwards:** each user can change their password in the app (*Profile → Change password*, needs a connection). When someone forgets it, a GRM manager sets a new one in the dashboard: *User Management → the user → Reset password* (asks the manager's own password). Nobody is forced to change the initial password for now.

**Configuration afterwards:** the wizard closes once finished. The administrator (GRM owner) adds or renames types, subtypes and categories in the dashboard menu **GRM configuration**; the phones get them at their next synchronisation.

### 4.4 Optional checks in the admin (`/admin/`)

Nothing is required. Useful views: *Periodic tasks* (scheduled jobs, all enabled), *Users*, *Government workers* (committee accounts), *Facilitators* (role FC / SC, covered villages).

### 4.5 Field acceptance test, then opening

Run the acceptance test on this production server **before** the GRM is opened to the field (checklist
`recette-emgp.html`): the imported accounts of one test village are used, nothing needs to be created.

When the test is over and before the opening, remove the test data **once**:

```bash
# 1. see what will be deleted (nothing is changed)
sudo docker compose exec django-app ./run.sh django purge_test_data --until 2026-12-05 --dry-run
# 2. delete (asks to type PURGER); --reactivate-accounts reactivates the accounts deactivated during the test
sudo docker compose exec django-app ./run.sh django purge_test_data --until 2026-12-05 --reactivate-accounts
```

- `--until` is the **last day of the test**. The command refuses to run if an issue or a comment is more
  recent, so it can never delete real issues after the opening.
- It deletes every issue with its history, comments, attachments (files included), the encrypted
  complainant names / contacts, the notification logs and the dashboard statistics; issue numbers restart
  at 1. The configuration, the categorisation and the accounts are kept.
- Give the initial password back to the test accounts whose password was changed (dashboard, *Reset
  password*).
- **Clear the app data on the test phones** (Android settings → Apps → eMGP → Storage → Clear data, or
  uninstall / reinstall): they still hold the test issues locally. Phones installed after the purge are
  not concerned.

### 4.6 Mobile application

The APK must point to the production API: set `API_AUTH_BASE_URL=https://<domain>` in `grm-mobile/config.prod/index.js`, then build the APK as described in `grm-mobile/README.md` (*Building the App*) and distribute it.

### 4.7 Publishing a new version of the mobile app (self-update)

Since app version 2.0.1, phones check `https://<domain>/api/mobile/latest-version/` at startup and every
6 hours, offer the update, download it (resumable after a network cut) and open the Android installer;
data, unsent issues and the session are kept. The APK is **not** part of the Docker image: it is uploaded
from the dashboard and stored in the `media` volume (`media/apk/`), served by nginx.

Fixed link for the user guide, without login, always the latest version: `https://<domain>/app/emgp.apk`.

1. In `grm-mobile/app.json`, increase `expo.version` and `expo.android.versionCode`, then build the APK
   (`grm-mobile/README.md`): it must be signed with the **same private key** as the previous one,
   otherwise Android refuses the update.
2. Dashboard → **Mobile app** (GRM owner or superuser) → choose the APK → *Publish*. The version is read
   from the APK itself; it must be newer than the last published one. Tick *Mandatory update* to prevent
   older versions from postponing it (can be toggled later in the list).

**Mandatory = older versions are refused by the server (since `v.2.1.4`).** Every API call of the app
carries its version (`App-Version` header, sent by all versions, 2.0.0 included). While a mandatory
release exists, calls from committee/FC/SC accounts on an older version are refused: `401` with
`code: app_version_obsolete` (the app shows its blocking screen; 2.0.3+ say that an update is needed),
`426` with a message and the download link on `/authentication/profile/` (shown by the app after
logging in again). Login, the version check and `/app/emgp.apk` stay open so phones can still update.
Phones on 2.0.0 (no self-update, other signing key) must uninstall and reinstall: their unsent issues
are lost. Untick *Mandatory* to accept the older versions again.

**Follow-up of the phones** (*Mobile app* page): version used by each mobile account at its last call,
count per version and per department, and *Export* → Excel file with a summary sheet and one sheet per
department listing the accounts without the latest version (outdated or never seen since `v.2.1.4`),
with their login and phone, for the follow-up calls.

nginx accepts large uploads on `/mobile-app/upload/` only (block in `nginx/default.conf`, 200 MB).
Without the dashboard, the same check and publication from the command line:
`./run.sh django publish_apk /tmp/eMGP-2.0.1.apk --notes "..." [--mandatory]` (file copied into the
container with `docker compose cp`).

---

## 5. Updating to a new version

```bash
# on your machine
docker build -t cosobenin/grm-app:v.2.3.5 GRM-Web-App-Benin/src && docker push cosobenin/grm-app:v.2.3.5
# on the VM
cd ~/docker-app
sed -i 's#^GRM_IMAGE=.*#GRM_IMAGE=cosobenin/grm-app:v.2.3.5#' .env
sudo docker compose pull && sudo docker compose up -d     # migrations run automatically
```

Rollback: put the previous tag back in `.env` and `docker compose up -d` (only if the new version added no migration that the old one cannot read).

**Phone numbers (once, after the update that brings `fix_phone_numbers`).** The accounts are saved with one number in the national format of the 2024 Benin numbering (`01 97 00 00 00`); the accounts imported before keep their old format until corrected:

```bash
sudo docker compose exec django-app ./run.sh django fix_phone_numbers           # report only, nothing written
sudo docker compose exec django-app ./run.sh django fix_phone_numbers --apply   # write the corrections
```

The report lists the numbers it could not recognise ("to check"): correct them by hand in User management.

---

## 6. Backups

Two things hold data: the **database** and the **media volume** (attachments, photos).

```bash
cd ~/docker-app
# database
sudo docker compose exec -T db pg_dump -U grm grm | gzip > backup-db-$(date +%F).sql.gz
# attachments and photos
sudo docker run --rm -v grm_media:/media -v "$PWD":/backup alpine tar czf /backup/backup-media-$(date +%F).tar.gz -C /media .
```

Restore the database into an empty one: `gunzip -c backup-db-XXXX.sql.gz | docker compose exec -T db psql -U grm grm`. After restoring attachments into the `grm_media` volume, run `sudo docker compose restart django-app`: at start it gives the restored files to the application account.

Schedule these two commands with the VM crontab (e.g. every night) and copy the files off the VM.

---

## 7. Useful commands

```bash
sudo docker compose ps                                   # state of the services
sudo docker compose logs -f django-app                   # application logs (also: celery-worker, celery-beat, nginx)
sudo docker compose exec django-app ./run.sh django shell # Django shell
sudo docker compose exec django-app ./run.sh django <command>
sudo docker compose restart django-app                   # after changing .env: sudo docker compose up -d
sudo docker compose down                                 # stop (volumes / data are kept)
```

**Do not run** `docker compose down -v`: it deletes the database and the attachments.

---

## 8. Things to know

- **HTTPS settings**: `manage.py check --deploy` warns about `SECURE_HSTS_SECONDS` and `SECURE_SSL_REDIRECT`. Both are the job of the domain provider that terminates HTTPS (redirect HTTP → HTTPS and HSTS there). Only if the provider cannot do HSTS, set `SECURE_HSTS_SECONDS=31536000` in `.env`.
- **No CouchDB, no MinIO, no MySQL**: the legacy `docker/database` stack was removed (CouchDB is deprecated, the other two were unused).
- **Attachments** are served by nginx under `/media/` with random file names and no directory listing; they are not protected by a login. Serving them through Django-checked links (X-Accel-Redirect) is listed in the backlog.
- **SMS and e-mails** stay in simulation (`MESSAGING_MODE` unset) until sending is budgeted: `docs/notifications.md`.
- `set_benin_demo` (demo data) is never run on this deployment.
- **The application does not run as root**: the containers start as root only to give the `media` and `staticfiles` volumes to the `app` account (uid 10001), then Django, gunicorn and Celery run as that account. `docker compose exec django-app ./run.sh …` follows the same rule.
