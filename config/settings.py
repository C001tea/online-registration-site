from pathlib import Path
from dotenv import load_dotenv
import os
from datetime import timedelta
import cloudinary
from corsheaders.defaults import default_headers
import dj_database_url

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent.parent


def env_list(name, default=''):
    return [item.strip() for item in os.getenv(name, default).split(',') if item.strip()]


SECRET_KEY = os.getenv('SECRET_KEY')

# HTTPS-домен API (Caddy, docs/HTTPS.md); задан — значит это боевой сервер
API_DOMAIN = os.getenv('API_DOMAIN', '').strip()

# os.getenv возвращает строку, а строка 'False' в Python — истина,
# поэтому DEBUG раньше был включён всегда.
# На боевом сервере DEBUG выключен всегда, что бы ни было в .env: отладочные страницы
# показывают посторонним список адресов API, код и настройки при ошибке
DEBUG = not API_DOMAIN and os.getenv('DEBUG', 'False').lower() in ('true', '1', 'yes')

# Через запятую: ALLOWED_HOSTS=api.example.md,172.20.10.2
ALLOWED_HOSTS = env_list('ALLOWED_HOSTS', 'localhost,127.0.0.1')
if DEBUG:
    ALLOWED_HOSTS.append('*')
if API_DOMAIN:
    ALLOWED_HOSTS.append(API_DOMAIN)

# Caddy передаёт исходную схему в X-Forwarded-Proto; без этого Django
# считает HTTPS-запросы обычными HTTP. Подделать заголовок снаружи нельзя:
# web открыт только для caddy, а caddy перезаписывает этот заголовок
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Для входа в Django admin по HTTPS (проверка Origin в CSRF)
CSRF_TRUSTED_ORIGINS = env_list('CSRF_TRUSTED_ORIGINS', '')
if API_DOMAIN:
    CSRF_TRUSTED_ORIGINS.append(f'https://{API_DOMAIN}')

# Куки Django admin — только по HTTPS. С доменом API (HTTPS через Caddy) — по умолчанию да
HTTPS_ONLY = os.getenv('HTTPS_ONLY', 'True' if API_DOMAIN else 'False').lower() in ('true', '1', 'yes')
SESSION_COOKIE_SECURE = HTTPS_ONLY
CSRF_COOKIE_SECURE = HTTPS_ONLY


# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'cloudinary_storage',
    'cloudinary',
    'rest_framework',
    'corsheaders',
    'bookings',
    'dashboard',
    'notifications',
    'finance',
    'superadmin',
    'retention',
    'feedback',
    'portfolio',
    'promo',
    'imports',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    # CorsMiddleware должен стоять до CommonMiddleware
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # X-Lang: ro — сайт записи на румынском (bookings/i18n.py)
    'bookings.i18n.ClientLanguageMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': 'business_db',
        'USER': 'artacsercs',
        'PASSWORD': os.getenv('DATA_BASE_PASSWORD'),
        'HOST': '127.0.0.1',
        'PORT': '5432',
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/

# Стандартные сообщения Django/DRF об ошибках — на русском
LANGUAGE_CODE = 'ru'

# Время записей и графиков мастеров — местное
TIME_ZONE = 'Europe/Chisinau'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/

STATIC_URL = 'static/'

# Адреса фронтенда через запятую: CORS_ALLOWED_ORIGINS=https://jcnails.md,http://localhost:5173
# '*' — разрешить всех (django-cors-headers не принимает '*' в списке и падает при старте)
CORS_ALLOWED_ORIGINS = env_list('CORS_ALLOWED_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173')
CORS_ALLOW_ALL_ORIGINS = DEBUG or '*' in CORS_ALLOWED_ORIGINS
CORS_ALLOW_HEADERS = (*default_headers, 'x-lang')
if '*' in CORS_ALLOWED_ORIGINS:
    CORS_ALLOWED_ORIGINS = []

# Токены клиентов сайта: access живёт час (украденный токен быстро бесполезен), сайт сам
# обновляет его по refresh (/api/auth/refresh/), поэтому вход держится 30 дней.
# У персонала свои сроки — dashboard/tokens.py
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=1),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=30),
}

# Общий кеш в базе: счётчики лимитов (перебор паролей, спам записей) одни на все процессы
# и не сбрасываются при деплое. Таблицу создаёт createcachetable (deploy.sh, docker-entrypoint.sh)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache',
    }
}

# Адрес встроенной админки Django — из .env (DJANGO_ADMIN_PATH): нестандартный путь
# не находят сканеры, перебирающие /admin/. Пусто — admin/
DJANGO_ADMIN_PATH = os.getenv('DJANGO_ADMIN_PATH', '').strip().strip('/') or 'admin'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
}

CLOUDINARY_STORAGE = {
    "CLOUD_NAME": "dznjgkiel",
    "API_KEY": os.getenv('API_KEY_CLOUDINARY'),
    "API_SECRET": os.getenv('API_SECRET_CLOUDINARY')
}

cloudinary.config(
    cloud_name = CLOUDINARY_STORAGE['CLOUD_NAME'],
    api_key = CLOUDINARY_STORAGE['API_KEY'],
    api_secret = CLOUDINARY_STORAGE['API_SECRET'],
    secure = True
)

STORAGES = {
    "default": {
        "BACKEND": "cloudinary_storage.storage.MediaCloudinaryStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

DATABASE_URL = os.getenv('DATABASE_URL')
if DATABASE_URL:
    DATABASES['default'] = dj_database_url.parse(DATABASE_URL)

STATIC_ROOT = BASE_DIR / 'staticfiles'
# Ошибки сервера → Sentry (без SENTRY_DSN выключено). Персональные данные не отправляются:
# ни пользователь, ни заголовки, ни тело запроса (там имена и телефоны клиентов)
SENTRY_DSN = os.getenv('SENTRY_DSN', '').strip()
if SENTRY_DSN:
    import sentry_sdk

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=os.getenv('SENTRY_ENVIRONMENT', 'production'),
        send_default_pii=False,
        max_request_body_size='never',
        traces_sample_rate=0.0,
    )

# Telegram-бот: подтверждения и напоминания (notifications/). Без токена бот выключен
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
TELEGRAM_BOT_USERNAME = os.getenv('TELEGRAM_BOT_USERNAME', '').strip().lstrip('@')
TELEGRAM_MAX_ATTEMPTS = 8

# --- Почта (подтверждение email, сброс пароля) ---
# SMTP любого сервиса (Brevo, Resend, Postmark, Amazon SES…): EMAIL_HOST, EMAIL_PORT,
# EMAIL_HOST_USER, EMAIL_HOST_PASSWORD (секрет), DEFAULT_FROM_EMAIL. Без EMAIL_HOST письма
# не отправляются, а регистрация салонов и «Забыли пароль?» выключены.
EMAIL_HOST = os.getenv('EMAIL_HOST', '').strip()
EMAIL_PORT = int(os.getenv('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_SSL = EMAIL_PORT == 465
EMAIL_USE_TLS = not EMAIL_USE_SSL
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'TimePoint <no-reply@timepoint.tech>')
# Тесты и e2e: EMAIL_BACKEND=django.core.mail.backends.filebased.EmailBackend + EMAIL_FILE_PATH
EMAIL_BACKEND = os.getenv('EMAIL_BACKEND') or (
    'django.core.mail.backends.smtp.EmailBackend' if EMAIL_HOST else 'django.core.mail.backends.dummy.EmailBackend')
EMAIL_FILE_PATH = os.getenv('EMAIL_FILE_PATH') or None
EMAIL_CONFIGURED = bool(EMAIL_HOST or os.getenv('EMAIL_BACKEND'))

# --- Самостоятельная регистрация салонов ---
# Включается SIGNUP_ENABLED=true и только при настроенной почте (без неё нельзя подтвердить email
# и восстановить пароль)
SIGNUP_ENABLED = EMAIL_CONFIGURED and os.getenv('SIGNUP_ENABLED', 'False').lower() in ('true', '1', 'yes')
TRIAL_DAYS = int(os.getenv('TRIAL_DAYS', '14'))
# Адрес панели для ссылок в письмах и адрес сайта записи салона ({slug})
PANEL_URL = os.getenv('PANEL_URL', 'https://timepoint.tech').rstrip('/')
SALON_URL_TEMPLATE = os.getenv('SALON_URL_TEMPLATE', 'https://{slug}.timepoint.tech')
# Ссылка «сбросить пароль» действует 2 часа
PASSWORD_RESET_TIMEOUT = 2 * 3600
