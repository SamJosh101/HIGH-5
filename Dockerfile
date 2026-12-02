# HIGH 5 on Render (docs/DEPLOY_RENDER_TIDB.md). Render builds this from GitHub.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# mysqlclient needs the MySQL client library to build; ca-certificates lets the
# encrypted TiDB connection check the server's certificate.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential pkg-config default-libmysqlclient-dev ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Collect CSS/JS/images for whitenoise. Placeholder values only make the settings
# load: nothing connects to a database and no real secret is used here.
RUN DJANGO_SECRET_KEY=build-only DB_USER=build-only python manage.py collectstatic --noinput

CMD ["sh", "deploy/start.sh"]
