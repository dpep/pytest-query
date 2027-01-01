import os

SECRET_KEY = "test"
DEBUG = False
USE_TZ = True
ROOT_URLCONF = "tests.django_app.urls"
INSTALLED_APPS = ["django.contrib.contenttypes", "tests.django_app"]
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
}
if os.environ.get("TEST_DB") == "postgres":
    # libpq's variables (PGHOST, PGUSER, PGPASSWORD...) say how to connect
    DATABASES["default"] = {"ENGINE": "django.db.backends.postgresql", "NAME": "postgres"}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
MIDDLEWARE = []
ALLOWED_HOSTS = ["*"]
