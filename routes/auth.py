import time
from urllib.parse import urlparse
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app
from flask_login import login_user, logout_user, login_required, current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired
from models.models import User

auth_bp = Blueprint("auth", __name__)

# Penyimpanan percobaan login gagal per kunci (IP + username)
_LOGIN_ATTEMPTS = {}


class LoginForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired(message="Username wajib diisi.")])
    password = PasswordField("Password", validators=[DataRequired(message="Password wajib diisi.")])
    submit = SubmitField("Masuk")


def is_safe_redirect_url(target: str) -> bool:
    """Mencegah open redirect dan URL ambigu yang dapat dinormalisasi browser."""
    if not isinstance(target, str) or not target:
        return False
    # Backslash dapat diperlakukan sebagai slash oleh sebagian browser. Karakter
    # kontrol juga ditolak agar tidak ada variasi parsing/header yang ambigu.
    if (
        "\\" in target
        or target != target.strip()
        or any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in target)
    ):
        return False
    try:
        parsed = urlparse(target)
    except ValueError:
        return False
    return (
        not parsed.scheme
        and not parsed.netloc
        and target.startswith("/")
        and not target.startswith("//")
        and parsed.path.startswith("/")
    )


def _attempt_key(username: str) -> str:
    ip = request.remote_addr or "unknown"
    return f"{ip}:{username.strip().lower()}"


def _prune_login_attempts(now: float, window: int, max_keys: int = 10000) -> None:
    """Buang catatan kedaluwarsa dan batasi memori dari percobaan username acak."""
    stale = []
    for attempt_key, timestamps in _LOGIN_ATTEMPTS.items():
        fresh = [stamp for stamp in timestamps if now - stamp < window]
        if fresh:
            _LOGIN_ATTEMPTS[attempt_key] = fresh
        else:
            stale.append(attempt_key)
    for attempt_key in stale:
        _LOGIN_ATTEMPTS.pop(attempt_key, None)
    while len(_LOGIN_ATTEMPTS) > max_keys:
        _LOGIN_ATTEMPTS.pop(next(iter(_LOGIN_ATTEMPTS)))


def _is_rate_limited(key: str) -> bool:
    now = time.time()
    window = current_app.config.get("LOGIN_LOCKOUT_SECONDS", 300)
    max_attempts = current_app.config.get("LOGIN_MAX_ATTEMPTS", 5)
    _prune_login_attempts(now, window)
    return len(_LOGIN_ATTEMPTS.get(key, [])) >= max_attempts


def _record_failed_attempt(key: str) -> None:
    now = time.time()
    window = current_app.config.get("LOGIN_LOCKOUT_SECONDS", 300)
    _prune_login_attempts(now, window)
    _LOGIN_ATTEMPTS.setdefault(key, []).append(now)


def _clear_attempts(key: str) -> None:
    _LOGIN_ATTEMPTS.pop(key, None)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    form = LoginForm()
    if form.validate_on_submit():
        uname = form.username.data.strip()
        key = _attempt_key(uname)
        if _is_rate_limited(key):
            flash("Terlalu banyak percobaan login gagal. Silakan tunggu beberapa menit.", "danger")
            return render_template("login.html", form=form), 429

        user = User.query.filter_by(username=uname).first()
        if user and user.check_password(form.password.data):
            _clear_attempts(key)
            login_user(user)
            flash("Login berhasil. Selamat datang di SPK KIP Kuliah.", "success")
            next_page = request.args.get("next", "")
            if is_safe_redirect_url(next_page):
                return redirect(next_page)
            return redirect(url_for("main.dashboard"))

        _record_failed_attempt(key)
        flash("Username atau password salah.", "danger")
    return render_template("login.html", form=form)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("Anda telah keluar dari sistem.", "info")
    return redirect(url_for("auth.login"))
