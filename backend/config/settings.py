from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
env_file = BASE_DIR.parent / ".env"
if env_file.exists():
    environ.Env.read_env(str(env_file))

SECRET_KEY = env("DJANGO_SECRET_KEY", default="change-me")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "django_celery_beat",
    "accounts",
    "budget",
    "market",
    "filings",
    "assistant",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": env("MYSQL_DATABASE", default="finance"),
        "USER": env("MYSQL_USER", default="finance"),
        "PASSWORD": env("MYSQL_PASSWORD", default=""),
        "HOST": env("MYSQL_HOST", default="db"),
        "PORT": env("MYSQL_PORT", default="3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

# Where the browsable API / admin login lands when no ?next= is given.
LOGIN_REDIRECT_URL = "/api/accounts/"

# The Vite dev server proxies /api to Django, so the SPA's requests carry
# its own origin; trust it for CSRF.
CSRF_TRUSTED_ORIGINS = env.list(
    "CSRF_TRUSTED_ORIGINS",
    default=["http://localhost:5173", "http://127.0.0.1:5173"],
)

# On the public HTTPS site (Tailscale Funnel) cookies should only travel over HTTPS.
SESSION_COOKIE_SECURE = env.bool("COOKIE_SECURE", default=False)
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE

CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=["http://localhost:5173", "http://127.0.0.1:5173"],
)

# Redis / Celery
REDIS_URL = env("REDIS_URL", default="redis://redis:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
# Every task is fire-and-forget; storing results would also make each
# publish first connect to the result backend, which retries for ~2 minutes
# when Redis is down.
CELERY_TASK_IGNORE_RESULT = True
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
# The DatabaseScheduler syncs these entries into its tables on startup.
CELERY_BEAT_SCHEDULE = {
    "refresh-watchlist-market-data": {
        "task": "market.tasks.refresh_watchlist_symbols",
        "schedule": env.int("MARKET_REFRESH_SECONDS", default=15 * 60),
    },
    "post-recurring-transactions": {
        "task": "budget.tasks.post_recurring_transactions",
        "schedule": 60 * 60,
    },
    # Catches items left unsummarized when Ollama was busy or down.
    "summarize-pending-news": {
        "task": "market.tasks.summarize_news_task",
        "schedule": 10 * 60,
    },
    # Reloads the model if Ollama restarted; a no-op while it's loaded.
    "keep-model-loaded": {
        "task": "assistant.tasks.warm_model",
        "schedule": 5 * 60,
    },
    # New Form 4 / Schedule 13D filings by tracked people and funds, from
    # SEC's live feed (which lists a filing minutes after it's accepted).
    "poll-tracked-filers": {
        "task": "filings.tasks.poll_tracked_filers",
        "schedule": env.int("FILINGS_POLL_SECONDS", default=2 * 60),
    },
    # Rechecks the last week of each tracked filer's EDGAR history for
    # anything the live feed missed.
    "catch-up-filings": {
        "task": "filings.tasks.catch_up_filings",
        "schedule": 6 * 60 * 60,
    },
}

# SEC EDGAR refuses requests without a contact in the User-Agent: a name and
# email, e.g. "Selfonomics you@example.com". Filing alerts stay off until set.
SEC_EDGAR_IDENTITY = env("SEC_EDGAR_IDENTITY", default="")

# Ollama / assistant
OLLAMA_HOST = env("OLLAMA_HOST", default="http://ollama:11434")
OLLAMA_MODEL = env("OLLAMA_MODEL", default="deepseek-r1:1.5b")
OLLAMA_NUM_PARALLEL = env.int("OLLAMA_NUM_PARALLEL", default=1)
# One context window for every request: Ollama reloads the model when it
# changes. 4096 tokens fits the largest real prompt (~2k tokens) plus a reply
# and a short reasoning pass; a smaller window means less memory per slot and
# less prompt to scan.
OLLAMA_NUM_CTX = env.int("OLLAMA_NUM_CTX", default=4096)
# CPU threads Ollama runs the model on; 0 lets Ollama pick (one per physical
# core). Part of the load settings, so every request sends the same value.
OLLAMA_NUM_THREAD = env.int("OLLAMA_NUM_THREAD", default=0)
# Keep the model's weights pinned in RAM so an idle model isn't paged out.
OLLAMA_USE_MLOCK = env.bool("OLLAMA_USE_MLOCK", default=True)
# Seconds Ollama keeps the model loaded after a request; negative = forever.
OLLAMA_KEEP_ALIVE = env.int("OLLAMA_KEEP_ALIVE", default=-1)
# Users with at most this many transactions get every row in the assistant's
# context; above it, only the rows a question is about (plus totals). On CPU
# each row costs about a second of prompt processing, so keep this small.
ASSISTANT_FULL_DATA_ROWS = env.int("ASSISTANT_FULL_DATA_ROWS", default=40)
# Hard cap on a chat reply's length; on CPU each token takes about half a
# second.
ASSISTANT_MAX_REPLY_TOKENS = env.int("ASSISTANT_MAX_REPLY_TOKENS", default=300)
# Extra tokens a reasoning model (R1) may spend thinking before it answers;
# Ollama counts them against the same limit as the reply.
ASSISTANT_MAX_THINKING_TOKENS = env.int("ASSISTANT_MAX_THINKING_TOKENS", default=256)
# Only questions at least this many words long get a reasoning pass; short
# ones are answered straight away, so their first words appear in seconds.
ASSISTANT_THINK_MIN_WORDS = env.int("ASSISTANT_THINK_MIN_WORDS", default=20)

# Email (signup verification codes). The console backend only prints
# messages to the backend log; point these at an SMTP server to send them.
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=10)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Selfonomics <no-reply@selfonomics.local>")

# Market data
FINNHUB_API_KEY = env("FINNHUB_API_KEY", default="")
FRED_API_KEY = env("FRED_API_KEY", default="")
