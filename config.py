import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        f"sqlite:///{os.path.join(BASE_DIR, 'instance', 'spk_kip.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Upload bukti prestasi (disimpan di luar static/public)
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "private_uploads")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB
    ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
    ALLOWED_MIMES = {"application/pdf", "image/png", "image/jpeg"}

    # Keamanan sesi & cookie
    PERMANENT_SESSION_LIFETIME = timedelta(hours=4)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = True

    # Pembatasan percobaan login
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_LOCKOUT_SECONDS = 300


class DevelopmentConfig(Config):
    DEBUG = False
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key-change-in-production"


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True

    _FORBIDDEN_VALUES = {
        "ganti-dengan-string-acak-minimal-32-karakter",
        "dev-only-insecure-key-change-in-production",
        "secret",
        "secretkey",
        "changeme",
        "placeholder",
        "test-secret-key",
        "password",
    }

    @classmethod
    def validate(cls):
        sk = os.environ.get("SECRET_KEY")
        if sk is None or not sk.strip():
            raise RuntimeError(
                "Konfigurasi produksi gagal: environment variable SECRET_KEY belum diatur atau kosong."
            )
        sk_clean = sk.strip()
        if len(sk_clean) < 32:
            raise RuntimeError(
                "Konfigurasi produksi gagal: SECRET_KEY terlalu pendek (minimal 32 karakter)."
            )
        sk_lower = sk_clean.lower()
        if sk_lower in cls._FORBIDDEN_VALUES or any(
            bad in sk_lower for bad in ("placeholder", "ganti-dengan", "dev-only", "changeme")
        ):
            raise RuntimeError(
                "Konfigurasi produksi gagal: SECRET_KEY menggunakan nilai placeholder atau default yang tidak aman."
            )
        if len(set(sk_clean)) < 10:
            raise RuntimeError(
                "Konfigurasi produksi gagal: SECRET_KEY memiliki tingkat keacakan terlalu rendah (minimal 10 karakter unik)."
            )


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SECRET_KEY = "test-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
