import os
import secrets
import sys
import tempfile
import unittest
from dotenv import load_dotenv

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import ProductionConfig


class TestEnvironmentConfig(unittest.TestCase):
    def test_dotenv_loading_and_strict_production_secret_key_validation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            valid_key = secrets.token_hex(32)
            with open(env_path, "w") as f:
                f.write(f"SECRET_KEY={valid_key}\n")
            os.environ.pop("SECRET_KEY", None)
            load_dotenv(env_path, override=True)
            self.assertEqual(os.environ.get("SECRET_KEY"), valid_key)
            ProductionConfig.validate()

            # 1. Environment variable tidak tersedia
            os.environ.pop("SECRET_KEY", None)
            with self.assertRaises(RuntimeError):
                ProductionConfig.validate()

            # 2. Secret key kosong
            os.environ["SECRET_KEY"] = "   "
            with self.assertRaises(RuntimeError):
                ProductionConfig.validate()

            # 3. Secret key terlalu pendek (< 32 karakter)
            os.environ["SECRET_KEY"] = "abc123"
            with self.assertRaises(RuntimeError):
                ProductionConfig.validate()

            # 4. Secret key placeholder
            os.environ["SECRET_KEY"] = "ganti-dengan-string-acak-minimal-32-karakter"
            with self.assertRaises(RuntimeError):
                ProductionConfig.validate()

            # 5. Secret key panjang tapi entropi rendah (karakter berulang)
            os.environ["SECRET_KEY"] = "a" * 40
            with self.assertRaises(RuntimeError):
                ProductionConfig.validate()


if __name__ == "__main__":
    unittest.main()
