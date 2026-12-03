import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from models import db
from models.models import User


def main():
    parser = argparse.ArgumentParser(description="Buat akun admin awal SPK KIP Kuliah.")
    parser.add_argument("--username", required=True, help="Username admin")
    parser.add_argument("--nama", default="Administrator KIP", help="Nama lengkap admin")
    args = parser.parse_args()

    # Password hanya dibaca dari prompt tersembunyi, tidak dari argumen CLI
    # yang dapat tersimpan pada shell history atau daftar proses.
    password = getpass.getpass("Masukkan password admin (minimal 12 karakter): ")
    confirmation = getpass.getpass("Ulangi password admin: ")
    if password != confirmation:
        print("Error: Konfirmasi password tidak cocok.")
        sys.exit(1)
    if len(password) < 12:
        print("Error: Password minimal 12 karakter.")
        sys.exit(1)

    app = create_app()
    with app.app_context():
        if User.query.filter_by(username=args.username.strip()).first():
            print(f"Error: Username '{args.username}' sudah terdaftar.")
            sys.exit(1)
        user = User(username=args.username.strip(), nama_lengkap=args.nama.strip(), role="admin")
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        print(f"Akun admin '{user.username}' berhasil dibuat.")


if __name__ == "__main__":
    main()
