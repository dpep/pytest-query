SECRET_KEY = "test"
DEBUG = False
USE_TZ = True
ROOT_URLCONF = "tests.django_app.urls"
INSTALLED_APPS = ["django.contrib.contenttypes", "tests.django_app"]
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
}
DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
MIDDLEWARE = []
ALLOWED_HOSTS = ["*"]
