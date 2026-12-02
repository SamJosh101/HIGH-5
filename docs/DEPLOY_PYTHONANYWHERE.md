# Hosting HIGH 5 on PythonAnywhere

> **Out of date for new free accounts.** PythonAnywhere free accounts created on or after
> 15 January 2026 have **no MySQL and no scheduled tasks**, and free web apps expire after
> **1 month** (not 3). This guide only works on the paid Developer plan (about $10/month) or
> an older free account. For free hosting use **[DEPLOY_RENDER_TIDB.md](DEPLOY_RENDER_TIDB.md)**.

This guide puts HIGH 5 online at **`https://yourname.pythonanywhere.com`**, a link you can
give your teacher. It uses PythonAnywhere's free *Beginner* plan, which has:

- **Real MySQL**, so the project's MySQL requirement still holds.
- **Gmail email**, so sign-up codes, password resets and tickets are sent. Gmail is the only email server free accounts may use.
- **An always-on site**, so the first visit is not slow.
- **A free HTTPS address** on `pythonanywhere.com`.

Everywhere below, replace **`yourname`** with your PythonAnywhere username.

> **Before you start:** the code must be on GitHub (`SamJosh101/HIGH-5`, public). Push your
> latest work first. Never upload `.env`. You will type the real values on PythonAnywhere in step 4.

---

## 1. Create the account

1. Go to <https://www.pythonanywhere.com> → **Pricing & signup** → **Create a Beginner account**.
2. Your username becomes the address: `yourname.pythonanywhere.com`. Choose it carefully.
3. Confirm your email address.

## 2. Download the code and install packages

Open **Consoles → Bash**. In the console, run:

```bash
git clone https://github.com/SamJosh101/HIGH-5.git
ls /usr/bin/python3.*          # see which Python versions are offered
mkvirtualenv --python=/usr/bin/python3.13 high5   # use the newest 3.1x listed (3.10 or newer)
cd ~/HIGH-5
pip install -r requirements.txt
```

`(high5)` at the start of the prompt means the virtual environment is active. Later, run
`workon high5` to switch it back on.

## 3. Create the MySQL database

1. Open the **Databases** tab.
2. Under **MySQL password**, set a database password. Use a new one, not your account password, and keep it somewhere safe.
3. Under **Create a database**, type `high5_db` and click **Create**.

PythonAnywhere names the database **`yourname$high5_db`**. The page also shows:

| Setting | Value |
|---|---|
| Database host | `yourname.mysql.pythonanywhere-services.com` |
| Username | `yourname` |
| Database name | `yourname$high5_db` |

## 4. Create the `.env` file on the server

First make a new secret key in the Bash console (`workon high5` first):

```bash
python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"
```

Then create the file:

```bash
nano ~/HIGH-5/.env
```

Paste this, and replace every `<...>` with your own value:

```ini
DJANGO_SECRET_KEY=<the key you just generated>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=yourname.pythonanywhere.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://yourname.pythonanywhere.com
DJANGO_BEHIND_HTTPS_PROXY=True
AUTO_COMPLETE_TRIPS_MINUTES=10

DB_ENGINE=mysql
DB_NAME=yourname$high5_db
DB_USER=yourname
DB_PASSWORD=<the MySQL password from step 3>
DB_HOST=yourname.mysql.pythonanywhere-services.com
DB_PORT=3306

EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_USE_SSL=False
EMAIL_HOST_USER=<your Gmail address>
EMAIL_HOST_PASSWORD=<your 16-letter Gmail App Password>
DEFAULT_FROM_EMAIL=HIGH 5 <your Gmail address>
EMAIL_TIMEOUT=10

TIME_ZONE=Africa/Lagos
BOOKING_CANCELLATION_CUTOFF_HOURS=5
CURRENCY_SYMBOL=₦
ASSET_VERSION=1
```

Save with **Ctrl+O**, **Enter**, then **Ctrl+X**. Some notes on these settings:

- **App Password:** the Gmail App Password is the same one in your own `.env`. See `docs/EMAIL_VERIFICATION.md`. It is not your normal Gmail password.
- **`AUTO_COMPLETE_TRIPS_MINUTES=10`:** the free plan has no hourly job. With this setting, the site completes finished trips itself, and adds their return trips, at most every 10 minutes while people use it (`config/middleware.py`).
- **`DJANGO_BEHIND_HTTPS_PROXY=True`:** PythonAnywhere handles HTTPS in front of Django. This tells Django the site is secure, so links in emails start with `https://`.

## 5. Set up the database tables, styles and an admin

```bash
cd ~/HIGH-5
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser      # your admin login for /dashboard/ and /transport/manage/
python manage.py check --deploy
```

`check --deploy` may print warnings about HSTS. Those are fine for a school project.

## 6. Create the web app

1. Open the **Web** tab → **Add a new web app** → **Next**.
2. Choose **Manual configuration**, not the "Django" option, because the project already exists.
3. Pick the **same Python version** as in step 2.

On the web app page:

| Section | Setting |
|---|---|
| **Code → Source code** | `/home/yourname/HIGH-5` |
| **Code → Working directory** | `/home/yourname/HIGH-5` |
| **Virtualenv** | `/home/yourname/.virtualenvs/high5` |

Then click the **WSGI configuration file** link (`/var/www/yourname_pythonanywhere_com_wsgi.py`).
Delete everything in it, paste this, change `yourname`, and **Save**:

```python
import os
import sys

path = "/home/yourname/HIGH-5"
if path not in sys.path:
    sys.path.insert(0, path)

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```

Back on the Web tab, under **Static files**, add:

| URL | Directory |
|---|---|
| `/static/` | `/home/yourname/HIGH-5/staticfiles` |
| `/media/` | `/home/yourname/HIGH-5/media` |

Under **Security**, switch **Force HTTPS** on. Then press the green **Reload** button.

Open `https://yourname.pythonanywhere.com`. The HIGH 5 homepage should appear.

## 7. Add routes, buses and trips

The online database starts empty, so passengers will see no trips. Log in with your admin
account and add them under **Transport**:

1. **Routes:** for example Lagos → Abuja. The return route is added automatically when a trip repeats.
2. **Buses.**
3. **Schedules:** trips dated **from today onwards**. Leave **Repeat this trip** on so each bus keeps going back and forth.

To try the passenger side, sign up with another email address. The 6-digit code should
arrive by email.

## 8. Check everything works

- [ ] The homepage loads with styles. If there are no styles, recheck the static files mapping, run `collectstatic`, and reload.
- [ ] Sign up: the verification code arrives in the inbox.
- [ ] Log in as a passenger: **Book a Trip → All trips** shows your trips. Book one, and the ticket email arrives.
- [ ] Log in as the admin: the Dashboard, Transport and Schedules pages work.

## Keeping it running

- **Every 3 months:** PythonAnywhere emails you a reminder. Open the **Web** tab and click **"Run until 3 months from today"**, or the free site is switched off.
- **Updating after you push new code:**

  ```bash
  cd ~/HIGH-5 && workon high5
  git pull
  pip install -r requirements.txt
  python manage.py migrate
  python manage.py collectstatic --noinput
  ```

  Then raise `ASSET_VERSION` in `.env` (1 → 2 …) so browsers fetch the new CSS and JS, and press **Reload** on the Web tab.
- **Optional daily task:** the free plan allows one scheduled task a day. Under **Tasks**, you can add:
  `cd /home/yourname/HIGH-5 && /home/yourname/.virtualenvs/high5/bin/python manage.py complete_bookings`.
  Page visits already do this every 10 minutes, so it is only a backup.

## If something goes wrong

Open the **Web** tab → **Log files** → **Error log**. The newest error is at the bottom.

| What you see | Fix |
|---|---|
| "Something went wrong :-(" | Read the error log. Often a typo in `.env` or the WSGI file. Reload after fixing. |
| `DisallowedHost` | `DJANGO_ALLOWED_HOSTS` must be exactly `yourname.pythonanywhere.com` |
| "CSRF verification failed" on forms | `DJANGO_CSRF_TRUSTED_ORIGINS` must be `https://yourname.pythonanywhere.com`, with `https://` |
| Page keeps redirecting | `DJANGO_BEHIND_HTTPS_PROXY=True` is missing |
| No CSS / plain page | Static files mapping (step 6), then `collectstatic` and reload |
| `Access denied for user` | `DB_USER`, `DB_PASSWORD`, `DB_NAME` (with `yourname$`) and `DB_HOST` from the Databases tab |
| Emails not arriving | The Gmail App Password and `EMAIL_HOST_USER`. Free accounts can only use `smtp.gmail.com`. Check the spam folder too. |

## Limits of the free plan

- One website and one MySQL database, with a small daily CPU allowance. That is enough for a class demo.
- Gmail is the only email server allowed. Gmail itself limits how many emails a day one account can send.
- The site is switched off if it is not extended every 3 months.

These limits come from PythonAnywhere's help pages at the time of writing (Dec 2026). The
exact button names on their site may differ slightly.
