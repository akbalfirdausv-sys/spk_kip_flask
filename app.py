import os
from dotenv import load_dotenv
from flask import Flask, render_template
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import BASE_DIR, DevelopmentConfig, ProductionConfig
from models import db
from models.migration import run_sqlite_migration
from models.models import User
from routes import auth_bp, main_bp, seleksi_bp
from services import ensure_default_kriteria_and_pengaturan

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Silakan login sebagai admin untuk mengakses halaman ini."
login_manager.login_message_category = "warning"

csrf = CSRFProtect()


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def create_app(config_class=None):
    load_dotenv(os.path.join(BASE_DIR, ".env"))

    app = Flask(__name__)
    if config_class is None:
        env = os.environ.get("FLASK_ENV", "development").lower()
        if env == "production":
            ProductionConfig.validate()
            config_class = ProductionConfig
        else:
            config_class = DevelopmentConfig

    app.config.from_object(config_class)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(os.path.join(app.root_path, "instance"), exist_ok=True)

    # Urutan wajib: Backup + Migrasi SEBELUM db.create_all()
    run_sqlite_migration(db_uri=app.config.get("SQLALCHEMY_DATABASE_URI"))

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(seleksi_bp)

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("login.html", form=None), 403

    @app.errorhandler(404)
    def not_found(_e):
        return "Halaman tidak ditemukan (404).", 404

    @app.errorhandler(500)
    def server_error(_e):
        return "Terjadi kesalahan internal server (500).", 500

    with app.app_context():
        db.create_all()
        ensure_default_kriteria_and_pengaturan()

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(debug=False)
