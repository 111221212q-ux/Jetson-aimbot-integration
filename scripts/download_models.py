#!/usr/bin/env python3
"""Download and verify prebuilt TensorRT engines and ONNX models from GitHub Releases.

Uses only the Python standard library so fresh Jetson Orin Nano and Windows checkouts
can fetch model assets without Git LFS bandwidth limits.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "111221212q-ux/Jetson-aimbot-integration"
DEFAULT_TAG = "models-v1"
CHECKSUM_ASSET = "SHA256SUMS.txt"

PACKS = {
    "recommended": ["engines-orin-nano-trt10.3-recommended-v1.zip"],
    "all": ["engines-orin-nano-trt10.3-all-v1.zip"],
    "onnx": ["onnx-models-v1.zip"],
    "recommended+onnx": [
        "engines-orin-nano-trt10.3-recommended-v1.zip",
        "onnx-models-v1.zip",
    ],
    "all+onnx": [
        "engines-orin-nano-trt10.3-all-v1.zip",
        "onnx-models-v1.zip",
    ],
}

ALLOWED_PREFIXES = ("engine/", "onnx/")
ALLOWED_SUFFIXES = (".engine", ".onnx")


def release_url(repo: str, tag: str, asset: str) -> str:
    return f"https://github.com/{repo}/releases/download/{tag}/{asset}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_checksums(text: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, name = parts[0].lower(), parts[1].lstrip("*").strip()
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            mapping[name] = digest
    return mapping


def validate_member_name(name: str) -> PurePosixPath:
    posix = PurePosixPath(name)
    if posix.is_absolute() or ".." in posix.parts or len(posix.parts) != 2:
        raise ValueError(f"Unsafe archive entry path: {name!r}")
    normalized = posix.as_posix()
    if not normalized.startswith(ALLOWED_PREFIXES) or not normalized.endswith(ALLOWED_SUFFIXES):
        raise ValueError(f"Unexpected archive entry: {name!r}")
    return posix


def safe_extract(archive_path: Path, dest_root: Path, overwrite: bool = True) -> list[str]:
    extracted: list[str] = []
    dest_resolved = dest_root.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        for info in infos:
            rel = validate_member_name(info.filename)
            target = (dest_resolved / rel.parts[0] / rel.parts[1]).resolve()
            if dest_resolved not in target.parents:
                raise ValueError(f"Archive entry escapes target root: {info.filename!r}")
            if target.exists() and not overwrite:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            extracted.append(rel.as_posix())
    return extracted


def download_file(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "jetson-aimbot-model-downloader/1"})
    with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last_pct = -1
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total > 0:
                pct = int(done * 100 / total)
                if pct >= last_pct + 10 or done == total:
                    print(f"  {dest.name}: {done / 1048576:.1f} / {total / 1048576:.1f} MB ({pct}%)", flush=True)
                    last_pct = pct


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download TensorRT engines and/or ONNX models from GitHub Releases."
    )
    parser.add_argument(
        "--pack",
        choices=sorted(PACKS),
        default="recommended",
        help="Asset bundle to download (default: recommended 4-game INT8/recommended engines).",
    )
    parser.add_argument("--repo", default=DEFAULT_REPO, help=f"GitHub owner/repo (default: {DEFAULT_REPO}).")
    parser.add_argument("--tag", default=DEFAULT_TAG, help=f"Release tag (default: {DEFAULT_TAG}).")
    parser.add_argument("--dest", type=Path, default=ROOT, help="Repository root directory to extract into.")
    parser.add_argument("--skip-checksum", action="store_true", help="Skip SHA256SUMS.txt verification.")
    parser.add_argument("--no-overwrite", action="store_true", help="Keep existing model files if already present.")
    parser.add_argument("--dry-run", action="store_true", help="Print download URLs without downloading.")
    args = parser.parse_args(argv)

    assets = PACKS[args.pack]
    if args.dry_run:
        if not args.skip_checksum:
            print(release_url(args.repo, args.tag, CHECKSUM_ASSET))
        for asset in assets:
            print(release_url(args.repo, args.tag, asset))
        return 0

    with tempfile.TemporaryDirectory(prefix="jetson-models-") as tmp:
        tmp_dir = Path(tmp)
        checksums: dict[str, str] = {}
        if not args.skip_checksum:
            sums_url = release_url(args.repo, args.tag, CHECKSUM_ASSET)
            sums_path = tmp_dir / CHECKSUM_ASSET
            print(f"Downloading {CHECKSUM_ASSET} from {sums_url} ...")
            try:
                download_file(sums_url, sums_path)
            except urllib.error.URLError as exc:
                print(f"ERROR: failed to download {CHECKSUM_ASSET}: {exc}", file=sys.stderr)
                print("Hint: verify the GitHub Release tag exists or pass --skip-checksum.", file=sys.stderr)
                return 1
            checksums = parse_checksums(sums_path.read_text(encoding="utf-8"))

        total_extracted: list[str] = []
        for asset in assets:
            url = release_url(args.repo, args.tag, asset)
            archive = tmp_dir / asset
            print(f"Downloading {asset} from {url} ...")
            try:
                download_file(url, archive)
            except urllib.error.URLError as exc:
                print(f"ERROR: failed to download {asset}: {exc}", file=sys.stderr)
                return 1
            if not args.skip_checksum:
                expected = checksums.get(asset)
                if not expected:
                    print(f"ERROR: {asset} not found in {CHECKSUM_ASSET}", file=sys.stderr)
                    return 1
                actual = sha256_file(archive)
                if actual != expected:
                    print(
                        f"ERROR: SHA256 mismatch for {asset}: expected {expected}, got {actual}",
                        file=sys.stderr,
                    )
                    return 1
                print(f"  Verified SHA256: {actual[:16]}...")
            extracted = safe_extract(archive, args.dest, overwrite=not args.no_overwrite)
            total_extracted.extend(extracted)
            print(f"  Extracted {len(extracted)} file(s) into {args.dest}")

    print(f"Done. Installed {len(total_extracted)} model file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
