"""
Django settings for config project.
"""

from pathlib import Path
from decouple import config
from django.templatetags.static import static

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Quick-start development settings
SECRET_KEY = config("SECRET_KEY")
# DEBUG também pode ser exportada pelo sistema (ex.: DEBUG=release no Nobara).
# Use uma variável própria para não colidir com o ambiente do terminal.
DEBUG = config("DJANGO_DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost,127.0.0.1").split(",")
LANGUAGE_CODE = "pt-br"
TIME_ZONE = config("TIME_ZONE", default="America/Sao_Paulo")
USE_I18N = True
USE_TZ = True

# Catálogo próprio em pt-BR para os textos do django-unfold que o Django
# não traduz sozinho (o pacote não vem com locale próprio).
LOCALE_PATHS = [BASE_DIR / "locale"]

# Application definition
INSTALLED_APPS = [
    'unfold',
    'unfold.contrib.filters',
    'unfold.contrib.forms',
    'unfold.contrib.inlines',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',

    # Seu app de contas
    'apps.accounts',
    'apps.core',
    'apps.allocations',
    'apps.courses',
    'apps.professors',
    'apps.extra_curricular',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.accounts.middleware.SuperadminVisualizationMiddleware',
    'apps.core.middleware.SystemErrorLoggingMiddleware',
    'apps.core.audit.AuditContextMiddleware',
    'apps.accounts.middleware.PasswordChangeForceMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Mantém os filtros das listagens até o usuário clicar no X.
    'apps.core.filtros_persistentes.FiltrosPersistentesMiddleware',
]

# Diagnóstico de lentidão: PROFILE_REQUESTS=1 mede tempo/queries por requisição
# (log "PERF ..." + cabeçalho Server-Timing). Desligado por padrão.
if config("PROFILE_REQUESTS", default=False, cast=bool):
    MIDDLEWARE.insert(0, 'apps.core.profiling.RequestProfilingMiddleware')

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        "DIRS": [BASE_DIR / "templates"],
        'APP_DIRS': True,
        'OPTIONS': {
            'builtins': ['apps.core.templatetags.horas', 'apps.core.templatetags.filtros_multiplos'],
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.accounts.context_processors.superadmin_visualization',
                'apps.core.context_processors.notificacoes',
                'apps.core.context_processors.ajuda_pagina',
                'apps.core.context_processors.delivery_window_context',
                'apps.core.filtros_persistentes.filtros_persistentes',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
    {'NAME': 'apps.accounts.validators.ComplexPasswordValidator'},
]

# Authentication
AUTH_USER_MODEL = 'accounts.User'

# Para onde o usuário vai após fazer login com sucesso
LOGIN_URL = 'login'

# Redireciona para o dashboard
LOGIN_REDIRECT_URL = 'dashboard'

# Após logout, vai para login
LOGOUT_REDIRECT_URL = 'login'

# Static files
STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Cache
REDIS_URL = config("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "allocgest-local-cache",
        }
    }

# Email
EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = config("EMAIL_HOST", default="localhost")
EMAIL_PORT = config("EMAIL_PORT", default=25, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=False, cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", default=False, cast=bool)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="no-reply@harpia.local")
HARPIA_NOTIFICATION_EMAIL = 'harpia@desup.faetec.rj.gov.br'
EMAIL_TIMEOUT = config("EMAIL_TIMEOUT", default=5, cast=int)

# Opcional: destinatário específico. Sem ele, o suporte usa a caixa
# institucional já definida em DEFAULT_FROM_EMAIL.
HARPIA_SUPPORT_EMAIL = config("HARPIA_SUPPORT_EMAIL", default="").strip()

# URL pública do sistema, usada para montar o link de login nos e-mails que
# não nascem de uma requisição (boas-vindas, comando de envio em lote).
# Em produção defina SITE_URL (ex.: https://harpiadesup.vercel.app). Se vazio,
# cai para o domínio de produção do Vercel e, por último, para o localhost.
_vercel_prod_host = config("VERCEL_PROJECT_PRODUCTION_URL", default="")
SITE_URL = (
    config("SITE_URL", default="")
    or (f"https://{_vercel_prod_host}" if _vercel_prod_host else "")
    or "http://localhost:8000"
).rstrip("/")

# Recuperação de senha por e-mail: token de uso único e cooldown anti-spam.
PASSWORD_RESET_TOKEN_TTL_SECONDS = config(
    "PASSWORD_RESET_TOKEN_TTL_SECONDS", default=3600, cast=int
)
PASSWORD_RESET_COOLDOWN_SECONDS = config(
    "PASSWORD_RESET_COOLDOWN_SECONDS", default=900, cast=int
)

# ---------------------------------------------------------------------------
# Observabilidade de erros 500 (CORR-005)
# ---------------------------------------------------------------------------
# Sem ADMINS + LOGGING o e-mail padrão de erro 500 do Django nunca dispara.
# Aqui configuramos:
#   - ADMINS: destinatários do e-mail automático de erro (o DEV / super admin).
#   - SERVER_EMAIL: remetente desse e-mail de erro.
#   - LOGGING: AdminEmailHandler (e-mail no 500, só quando DEBUG=False) +
#     handlers de console e arquivo rotativo para os loggers `django` e
#     `django.request` (traceback sempre acessível localmente/em produção).
#
# NUNCA hardcode e-mail pessoal no repositório — defina por variável de ambiente:
#   ADMINS_EMAILS="Dev Harpia <dev@exemplo.com>,outra.pessoa@exemplo.com"
# (aceita "Nome <email>" ou apenas "email", separados por vírgula). Vazio => sem
# admins (fallback seguro: nenhum e-mail é enviado, apenas console/arquivo).

def _parse_admins(raw):
    """Converte "Nome <email>,email2" em [("Nome", "email"), ("Admin", "email2")]."""
    parsed = []
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "<" in entry and ">" in entry:
            name = entry.split("<", 1)[0].strip() or "Admin"
            email = entry.split("<", 1)[1].split(">", 1)[0].strip()
        else:
            name, email = "Admin", entry
        if email:
            parsed.append((name, email))
    return parsed


ADMINS = _parse_admins(config("ADMINS_EMAILS", default=""))
MANAGERS = ADMINS

# Remetente do e-mail de erro do servidor (500). Cai no DEFAULT_FROM_EMAIL se
# não for definido explicitamente por ambiente.
SERVER_EMAIL = config("SERVER_EMAIL", default=DEFAULT_FROM_EMAIL)

# include_html no e-mail de erro traz o traceback interativo completo (mais dados
# sensíveis). Padrão False (traceback em texto puro já basta e é mais seguro);
# habilite via ADMIN_EMAIL_INCLUDE_HTML=True se precisar do relatório completo.
ADMIN_EMAIL_INCLUDE_HTML = config("ADMIN_EMAIL_INCLUDE_HTML", default=False, cast=bool)

DJANGO_LOG_LEVEL = config("DJANGO_LOG_LEVEL", default="INFO")

LOG_DIR = BASE_DIR / "logs"
if config("VERCEL", default=""):
    # Vercel seta VERCEL=1 automaticamente em build e runtime. O runtime da
    # function é sempre somente-leitura fora de /tmp — nem tenta: só console
    # (que o próprio Vercel já captura como log da function).
    LOG_DIR = None
else:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        # mkdir com exist_ok=True não falha se o diretório já existir (ex.:
        # foi criado antes num filesystem gravável) mesmo que agora esteja
        # somente-leitura — por isso testamos a escrita de um arquivo de
        # verdade, não só a criação do dir.
        _log_dir_probe = LOG_DIR / ".write_test"
        _log_dir_probe.touch()
        _log_dir_probe.unlink()
    except OSError:
        # Filesystem somente-leitura (outros ambientes efêmeros): só console.
        LOG_DIR = None

_error_handlers = ["console"] + (["file"] if LOG_DIR else [])

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
    },
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name} {process:d}/{thread:d} {message}",
            "style": "{",
        },
        "simple": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        # AdminEmailHandler só envia quando DEBUG=False (filtro require_debug_false)
        # e quando há ADMINS definidos — em dev fica inerte automaticamente.
        "mail_admins": {
            "level": "ERROR",
            "class": "django.utils.log.AdminEmailHandler",
            "filters": ["require_debug_false"],
            "include_html": ADMIN_EMAIL_INCLUDE_HTML,
        },
    },
    "root": {
        "handlers": ["console"],
        "level": DJANGO_LOG_LEVEL,
    },
    "loggers": {
        "django": {
            "handlers": _error_handlers,
            "level": DJANGO_LOG_LEVEL,
            "propagate": False,
        },
        # django.request loga todo erro 500 (uncaught) em nível ERROR — é aqui
        # que o e-mail ao super admin dispara em produção.
        "django.request": {
            "handlers": _error_handlers + ["mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}

# Handler de arquivo rotativo — só adicionado se houver diretório de logs gravável.
if LOG_DIR:
    LOGGING["handlers"]["file"] = {
        "level": "ERROR",
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(LOG_DIR / "errors.log"),
        "maxBytes": 5 * 1024 * 1024,
        "backupCount": 5,
        "formatter": "verbose",
        "encoding": "utf-8",
    }

# Celery
CELERY_BROKER_URL = config("CELERY_BROKER_URL", default=REDIS_URL or "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = config("CELERY_RESULT_BACKEND", default=REDIS_URL or "redis://localhost:6379/0")
CELERY_TASK_ALWAYS_EAGER = config("CELERY_TASK_ALWAYS_EAGER", default=not bool(REDIS_URL), cast=bool)
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

UNFOLD = {
    "SITE_TITLE": "Harpia",
    "SITE_HEADER": "Harpia",
    # O acesso ao sistema operacional é escolhido no painel inicial (DESUP
    # ou uma unidade). O link genérico do Unfold causava um redirecionamento
    # circular para o superadmin e repetia essa função.
    "SITE_URL": None,
    # CSS próprio do painel (cabeçalho, cartões, tabelas, auditoria). O Unfold só inclui as
    # classes Tailwind que ele mesmo usa; estilos novos precisam vir deste arquivo.
    "STYLES": [
        lambda request: static("css/superadmin.css"),
    ],
    # Busca rápida (Ctrl+K / ⌘K): procura nos cadastros que têm `search_fields` e nas páginas do menu.
    "COMMAND": {
        "search_models": True,
        "show_history": True,
    },
    "SITE_ICON": {
        "light": lambda request: static("img/logo-harpia-colorida-modificada.PNG"),
        "dark": lambda request: static("img/logo-harpia-colorida-modificada.PNG"),
    },
    "SITE_LOGO": {
        "light": lambda request: static("img/logo-harpia-colorida-modificada.PNG"),
        "dark": lambda request: static("img/logo-harpia-colorida-modificada.PNG"),
    },
    "SITE_SYMBOL": "hub",
    # Paleta ancorada no azul da marca Harpia (#025c9f), o mesmo usado no
    # app principal em static/css/dashboard.css (--azul-escuro / --azul-medio).
    "COLORS": {
        "primary": {
            "50": "240 248 255",
            "100": "219 237 252",
            "200": "179 216 247",
            "300": "130 190 240",
            "400": "79 155 217",
            "500": "33 118 187",
            "600": "2 92 159",
            "700": "2 74 128",
            "800": "8 58 100",
            "900": "12 46 79",
        },
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": False,
        # Títulos e links abaixo são strings literais (não gettext_lazy /
        # reverse_lazy) de propósito: o build do Vercel serializa
        # django.conf.settings com json.dumps antes dos apps do Django
        # estarem prontos, e forçar a avaliação de um lazy object nesse
        # momento quebra com "AppRegistryNotReady". Como o app não tem
        # troca de idioma (LANGUAGE_CODE fixo em pt-br), gettext_lazy não
        # tinha efeito prático aqui mesmo.
        "navigation": [
            {
                "title": "Pessoas",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Professores",
                        "icon": "school",
                        "link": "/admin/professors/professor/",
                    },
                    {
                        "title": "Tipos de Contrato",
                        "icon": "badge",
                        "link": "/admin/professors/contracttype/",
                    },
                    {
                        "title": "Disponibilidades",
                        "icon": "event_available",
                        "link": "/admin/professors/availability/",
                    },
                    {
                        "title": "Ausências",
                        "icon": "event_busy",
                        "link": "/admin/professors/absencerecord/",
                    },
                ],
            },
            {
                "title": "Gestão Acadêmica",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Cursos",
                        "icon": "menu_book",
                        "link": "/admin/courses/course/",
                    },
                    {
                        "title": "Cursos por Unidade",
                        "icon": "domain",
                        "link": "/admin/courses/courseunit/",
                    },
                    {
                        "title": "Componentes Curriculares",
                        "icon": "book_4",
                        "link": "/admin/courses/curricularcomponent/",
                    },
                    {
                        "title": "Matrizes Curriculares",
                        "icon": "account_tree",
                        "link": "/admin/courses/curriculummatrix/",
                    },
                    {
                        "title": "Componentes da Matriz",
                        "icon": "view_list",
                        "link": "/admin/courses/matrixcomponent/",
                    },
                    {
                        "title": "Turmas",
                        "icon": "groups",
                        "link": "/admin/courses/classgroup/",
                    },
                ],
            },
            {
                "title": "Alocação & Extracurricular",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Alocações Curriculares",
                        "icon": "calendar_month",
                        "link": "/admin/allocations/alocacaocurricular/",
                    },
                    {
                        "title": "Pendências Extracurriculares",
                        "icon": "assignment_late",
                        "link": "/admin/extra_curricular/pendenciaextra/",
                    },
                ],
            },
            {
                "title": "Configurações do Sistema",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Unidades",
                        "icon": "account_balance",
                        "link": "/admin/core/unidade/",
                    },
                    {
                        "title": "Janelas de Entrega",
                        "icon": "lock_clock",
                        "link": "/admin/core/janelaentrega/",
                    },
                    {
                        "title": "Notificações",
                        "icon": "notifications",
                        "link": "/admin/core/notificacao/",
                    },
                    {
                        "title": "Comunicação",
                        "icon": "mail",
                        "link": "/admin/core/configuracaocomunicacao/",
                    },
                    {
                        "title": "Auditoria Global",
                        "icon": "history",
                        "link": "/admin/core/auditoriaglobal/",
                    },
                    {
                        "title": "Erros do Sistema",
                        "icon": "bug_report",
                        "link": "/admin/core/errosistema/",
                    },
                ],
            },
            {
                "title": "Usuários & Permissões",
                "separator": True,
                "collapsible": True,
                "items": [
                    {
                        "title": "Usuários",
                        "icon": "person",
                        "link": "/admin/accounts/user/",
                    },
                    {
                        "title": "Grupos",
                        "icon": "group",
                        "link": "/admin/auth/group/",
                    },
                ],
            },
        ],
    },
}

# CORS Configuration
CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS",
    default="http://localhost:3000,http://localhost:8000"
).split(",")

# Supabase Storage
SUPABASE_URL = config("SUPABASE_URL", default="")
SUPABASE_KEY = config("SUPABASE_KEY", default="")
SUPABASE_SERVICE_ROLE_KEY = config("SUPABASE_SERVICE_ROLE_KEY", default="")

if SUPABASE_URL and SUPABASE_KEY:
    STORAGES = {
        "default": {
            "BACKEND": "apps.core.storage.SupabaseStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
else:
    # Use default storage for development
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
