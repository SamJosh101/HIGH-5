# Hosting HIGH 5 for free: Render + TiDB Cloud + Brevo

The result is a public link such as **`https://high5.onrender.com`** that you can give your
teacher. It is built from three free services:

| Service | Job | Why this one |
|---|---|---|
| **Render** | runs the Django site from GitHub | free web hosting; builds from the `Dockerfile` in this repo |
| **TiDB Cloud (Starter)** | the database | free and **MySQL-compatible**: HIGH 5 connects with its normal MySQL settings |
| **Brevo** | sends the emails (codes, password resets, tickets) | Render's free plan blocks email ports (SMTP), so emails go through Brevo's web API instead (free: 300/day) |

> **Be honest with your teacher about the database:** TiDB speaks MySQL and HIGH 5 uses it
> through Django's MySQL backend, but it is *MySQL-compatible*, not Oracle MySQL 8. The
> project itself is developed and tested on MySQL 8 (`python manage.py test` on your PC).
> The full test suite (225 tests) also passed against TiDB Cloud on 3 Dec 2026, run from a
> Windows PC with PyMySQL. Known differences: TiDB reports itself as MySQL 8.0.11, so Django
> skips the database CHECK constraints on Bus, Route and Schedule (warning `models.W027`);
> the forms and models still enforce those rules. TiDB also cannot add a column together with
> a key in one step, so `transport/migrations/0004` adds `repeated_from` in two steps.

**Never** put passwords or keys in GitHub, in this chat, or in any committed file. They go in
three places only: TiDB's dashboard, Render's dashboard, and your local `.env.tidb` (which git
ignores).

---

## Part A – Create the database (TiDB Cloud)

1. Sign up at <https://tidbcloud.com>.
2. **Create Cluster** → plan **Starter** (free) → cloud **AWS**, region **Frankfurt (eu-central-1)**
   (the same area as the Render service) → name it `high5` → **Create**.
3. When the cluster is ready, click **Connect**:
   - Connection type: **Public**.
   - Click **Generate Password** and copy it somewhere safe *now*. It is shown once.
   - Note the **Host** (like `gateway01.eu-central-1.prod.aws.tidbcloud.com`), **Port** `4000`
     and **User** (like `xxxxxxxx.root`).
   - Download the **CA certificate** (`isrgrootx1.pem`) and save it as
     `C:\Users\HomePC\Documents\HIGH 5\isrgrootx1.pem` (git ignores `*.pem`).
4. Open the cluster's **SQL Editor** and run:

   ```sql
   CREATE DATABASE high5_db;
   ```

## Part B – Set up the tables and your admin from your PC

Your PC can talk to TiDB directly, so the tables and the first admin are created from here.
This also proves HIGH 5 works on TiDB *before* it goes online.

1. In the project folder, copy `.env` to a new file **`.env.tidb`** (git ignores it).
2. Open `.env.tidb` in Notepad and change only the database lines:

   ```ini
   DB_ENGINE=mysql
   DB_HOST=<Host from Part A>
   DB_PORT=4000
   DB_NAME=high5_db
   DB_USER=<User from Part A>
   DB_PASSWORD=<the generated password>
   DB_SSL_CA=C:\Users\HomePC\Documents\HIGH 5\isrgrootx1.pem
   DB_TEST_NAME=test_high5_db
   DB_DRIVER=pymysql
   ```

   `DB_DRIVER=pymysql` is needed on Windows only: the Windows build of `mysqlclient` cannot
   open TiDB's encrypted connection (`TLS/SSL error ... SEC_E_DECRYPT_FAILURE`). PyMySQL is
   a local helper and is **not** in `requirements.txt`; Render uses `mysqlclient` and
   does not need it.

3. In PowerShell, in the project folder:

   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
   ```powershell
   pip install "PyMySQL>=1.1,<2"
   ```
   ```powershell
   $env:HIGH5_ENV_FILE = ".env.tidb"
   ```
   ```powershell
   python manage.py migrate
   ```
   ```powershell
   python manage.py createsuperuser
   ```
   ```powershell
   Remove-Item Env:HIGH5_ENV_FILE
   ```

   `HIGH5_ENV_FILE` tells HIGH 5 to read `.env.tidb` instead of `.env` for these commands only.
   The last line switches back to your local MySQL; closing PowerShell does the same.

4. **Recommended:** ask Claude to run the full test suite against TiDB
   (`$env:HIGH5_ENV_FILE=".env.tidb"; python manage.py test`). It creates and deletes a
   separate `test_high5_db` on TiDB and shows whether anything behaves differently from MySQL.

## Part C – Email (Brevo)

You already use Brevo for Trade Pilot, so you can use the same account.

1. **Senders, domains & dedicated IPs → Senders:** make sure the address you want to send
   from (for example your Gmail) is **verified**. Brevo refuses emails from unverified senders.
2. **SMTP & API → API keys → Generate a new API key**, name it `HIGH 5`, copy it.
3. **Security → Authorised IPs:** if IP blocking is on, turn it **off** (or Render's changing
   addresses will be refused with "unrecognised IP address").

## Part D – Put the site online (Render)

1. In Render: **New → Blueprint** → connect GitHub → choose **`SamJosh101/HIGH-5`** →
   branch `main`. Render reads `render.yaml` and shows one web service, **high5** (free).
2. Render asks for the secret values (`sync: false` in `render.yaml`). Fill in:

   | Key | Value |
   |---|---|
   | `DB_HOST` | TiDB Host (Part A) |
   | `DB_USER` | TiDB User |
   | `DB_PASSWORD` | TiDB generated password |
   | `BREVO_API_KEY` | the Brevo key (Part C) |
   | `DEFAULT_FROM_EMAIL` | `HIGH 5 <your-verified-sender@gmail.com>` |

   Everything else is already set by `render.yaml`: a generated `DJANGO_SECRET_KEY`,
   `DJANGO_DEBUG=False`, HTTPS, the TiDB port and certificate path, the Brevo backend,
   automatic trip completion every 10 minutes, Africa/Lagos time.
3. Click **Apply**. The first build takes about 5–10 minutes (watch **Logs**). When you see
   `Listening at: http://0.0.0.0:10000`, open the address at the top of the page, e.g.
   `https://high5.onrender.com` (Render adds letters if `high5` is taken).

The site's own address is added to the allowed hosts and trusted origins automatically
(`RENDER_EXTERNAL_HOSTNAME`), so there is nothing else to configure.

## Part E – Add data and check

The online database starts empty. Log in with the admin from Part B and, under **Transport**,
add routes, buses and trips **from today on** (leave *Repeat this trip* on).

- [ ] Homepage loads with styles.
- [ ] Sign up with another email: the 6-digit code arrives (check spam the first time).
- [ ] As a passenger: **Book a Trip → All trips** shows the trips; booking one emails the ticket.
- [ ] As the admin: Dashboard, Transport and Schedules work.

## Updating the site

Push to `main` and Render rebuilds and redeploys by itself; new migrations run automatically
when the site starts (`deploy/start.sh`). After CSS/JS changes, raise `ASSET_VERSION` in
Render → **Environment** (1 → 2 …) so browsers load the new files.

## Things to know about the free plans

- **Render sleeps** after about 15 minutes without visitors. The next visit takes about a
  minute to wake it. Open the link a few minutes before your teacher does.
- Trips are completed (and their return trips added) when someone uses the site, at most
  every 10 minutes: Render's free plan has no scheduled jobs.
- Brevo free: 300 emails a day. TiDB Starter free has generous monthly limits for a demo.
- Free plans change. These facts were checked in December 2026.

## If something goes wrong

Render → your service → **Logs** shows the error.

| What you see | Fix |
|---|---|
| Build fails at `pip install` | Read the log line above the error; tell Claude |
| `Can't connect to MySQL server` / `Access denied` | `DB_HOST`, `DB_USER`, `DB_PASSWORD` in Render; `DB_PORT` must be `4000` |
| `SSL connection error` | `DB_SSL_CA` must be `/etc/ssl/certs/ca-certificates.crt` on Render |
| `Unknown database 'high5_db'` | Run `CREATE DATABASE high5_db;` in TiDB's SQL Editor (Part A.4) |
| Emails never arrive, log says `Brevo refused the email (401)` | Wrong `BREVO_API_KEY`, or Authorised IPs blocking is on (Part C.3) |
| `Brevo refused the email (400)` about the sender | Verify the sender address in Brevo, and use it in `DEFAULT_FROM_EMAIL` |
| Page shows "Bad Request (400)" | Open the exact address Render shows (with `https://`) |
| CSRF error on forms | Same as above; if you added a custom domain, add it to `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` (`https://...`) |
