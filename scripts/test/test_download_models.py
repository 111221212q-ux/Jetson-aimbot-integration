"""Unit tests for scripts/download_models.py."""
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import download_models


class DownloadModelsTests(unittest.TestCase):
    def test_release_url_and_checksum_parser(self):
        url = download_models.release_url("owner/repo", "models-v1", "onnx-models-v1.zip")
        self.assertEqual(
            url,
            "https://github.com/owner/repo/releases/download/models-v1/onnx-models-v1.zip",
        )
        h1 = "a" * 64
        h2 = "0123456789abcdef" * 4
        parsed = download_models.parse_checksums(
            f"# comment\n{h1}  onnx-models-v1.zip\n{h2} *engines-v1.zip\ninvalid line\n"
        )
        self.assertEqual(parsed, {"onnx-models-v1.zip": h1, "engines-v1.zip": h2})

    def test_safe_extract_allows_engine_and_onnx_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            good_zip = tmp_path / "good.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("engine/test.engine", b"ENGDATA")
                zf.writestr("onnx/test.onnx", b"ONNXDATA")
            dest = tmp_path / "repo"
            extracted = download_models.safe_extract(good_zip, dest)
            self.assertEqual(sorted(extracted), ["engine/test.engine", "onnx/test.onnx"])
            self.assertEqual((dest / "engine" / "test.engine").read_bytes(), b"ENGDATA")
            self.assertEqual((dest / "onnx" / "test.onnx").read_bytes(), b"ONNXDATA")

            # Respects overwrite=False
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("engine/test.engine", b"NEWDATA")
            skipped = download_models.safe_extract(good_zip, dest, overwrite=False)
            self.assertEqual(skipped, [])
            self.assertEqual((dest / "engine" / "test.engine").read_bytes(), b"ENGDATA")

            # Rejects path traversal and unexpected paths
            for bad_entry in ("../evil.engine", "/abs/test.engine", "scripts/evil.py", "engine/sub/a.engine"):
                bad_zip = tmp_path / "bad.zip"
                with zipfile.ZipFile(bad_zip, "w") as zf:
                    zf.writestr(bad_entry, b"BAD")
                with self.assertRaises(ValueError):
                    download_models.safe_extract(bad_zip, dest)


if __name__ == "__main__":
    unittest.main()
