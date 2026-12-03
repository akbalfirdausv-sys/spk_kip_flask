import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from models import db
from services import ensure_default_kriteria_and_pengaturan


def main():
    app = create_app()
    with app.app_context():
        db.create_all()
        ensure_default_kriteria_and_pengaturan()
        print("Database SQLite, backup/migrasi skema, dan parameter default berhasil diinisialisasi.")


if __name__ == "__main__":
    main()
