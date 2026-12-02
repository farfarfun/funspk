#!/usr/bin/env python3
"""Upload built SPK files and catalog.json to an Aliyun Yunxiao Generic Packages repository."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_URL = "https://farfarfun-cn-hangzhou.devops.aliyuncs.com/packages/api/protocol/generic/funpackage"


def parse_spk_version(filename: str) -> str:
    m = re.match(r"^[^-]+-([0-9][0-9A-Za-z._-]*?)-(?:x86_64|armv8|noarch)\.spk$", filename)
    return m.group(1) if m else "latest"


def read_from_funsecret(repo_name: str, repo_type: str = "generic") -> tuple[str, str, str]:
    from funsecret import read_secret

    def _get(field: str) -> str:
        return (
            read_secret(
                cate1="funpub",
                cate2="aliyun",
                cate3=repo_type,
                cate4=repo_name,
                cate5=field,
            )
            or ""
        )

    return _get("repo_url"), _get("username"), _get("password")


def remote_exists(repo_url: str, username: str, password: str, remote_path: str, version: str) -> bool:
    clean_repo = repo_url.rstrip("/")
    clean_path = remote_path.lstrip("/")
    encoded_path = quote(clean_path, safe="/")
    url = f"{clean_repo}/files/{encoded_path}?version={quote(version)}"
    safe_user = username.replace("\\", "\\\\").replace('"', '\\"')
    safe_pass = password.replace("\\", "\\\\").replace('"', '\\"')
    curl_cfg = f'user = "{safe_user}:{safe_pass}"\n'
    proc = subprocess.run(
        ["curl", "-sS", "-K", "-", "-o", "/dev/null", "-w", "%{http_code}", "-I", url],
        input=curl_cfg,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "200"


def upload_one(repo_url: str, username: str, password: str, local_file: Path, remote_path: str, version: str) -> None:
    clean_repo = repo_url.rstrip("/")
    clean_path = remote_path.lstrip("/")
    if remote_exists(repo_url, username, password, clean_path, version):
        print(f"[aliyun] already exists (HEAD 200), skipping: {clean_path}@{version}")
        return
    encoded_path = quote(clean_path, safe="/")
    url = f"{clean_repo}/files/{encoded_path}?version={quote(version)}&fileName={quote(local_file.name)}"
    print(f"[aliyun] uploading {local_file.name} ({local_file.stat().st_size / 1024 / 1024:.2f} MB) -> {clean_path}@{version}")

    # Pass Basic Auth via curl config stdin so credentials never appear in argv/ps.
    safe_user = username.replace("\\", "\\\\").replace('"', '\\"')
    safe_pass = password.replace("\\", "\\\\").replace('"', '\\"')
    curl_cfg = f'user = "{safe_user}:{safe_pass}"\n'

    cmd = [
        "curl",
        "-sS",
        "-K",
        "-",
        "-w",
        "\n%{http_code}",
        "-X",
        "POST",
        "-F",
        f"file=@{local_file}",
        url,
    ]
    proc = subprocess.run(cmd, input=curl_cfg, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"curl failed ({proc.returncode}): {proc.stderr.strip()}")

    lines = proc.stdout.rsplit("\n", 1)
    body = lines[0] if len(lines) == 2 else ""
    code = int(lines[-1].strip() or "0")
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        payload = {}

    if payload.get("errorCode") == "300005":
        print(f"[aliyun] already exists, skipping: {clean_path}@{version}")
        return

    if code < 200 or code >= 300 or payload.get("successful") is False:
        raise RuntimeError(f"Aliyun upload failed (HTTP {code}) for {remote_path}: {body[:300]}")
    print(f"[aliyun] ok (HTTP {code}): {clean_path}@{version}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload SPKs and catalog.json to Aliyun Yunxiao Generic repo.")
    parser.add_argument("--dist-dir", default=str(BASE_DIR / "dist"))
    parser.add_argument("--site-dir", default=str(BASE_DIR / "site"))
    parser.add_argument("--prefix", default=os.environ.get("ALIYUN_PACKAGES_PREFIX", "funspk"))
    parser.add_argument("--repo-name", default="", help="Optional funsecret repo name (e.g. funpackage)")
    parser.add_argument("--repo-url", default=os.environ.get("ALIYUN_PACKAGES_REPO_URL", ""))
    parser.add_argument("--username", default=os.environ.get("ALIYUN_PACKAGES_USERNAME", ""))
    parser.add_argument("--password", default=os.environ.get("ALIYUN_PACKAGES_PASSWORD", ""))
    args = parser.parse_args()

    repo_url, username, password = args.repo_url, args.username, args.password
    if args.repo_name and (not repo_url or not username or not password):
        s_url, s_user, s_pass = read_from_funsecret(args.repo_name)
        repo_url = repo_url or s_url
        username = username or s_user
        password = password or s_pass

    repo_url = repo_url or DEFAULT_REPO_URL
    if not username or not password:
        print("[aliyun] Missing credentials (set --repo-name or ALIYUN_PACKAGES_USERNAME/PASSWORD).", file=sys.stderr)
        sys.exit(1)

    prefix = args.prefix.strip("/")
    dist_dir = Path(args.dist_dir)
    site_dir = Path(args.site_dir)

    spk_files = sorted(dist_dir.glob("*.spk"))
    if not spk_files:
        raise RuntimeError(f"No .spk files found in {dist_dir}")

    for spk in spk_files:
        version = parse_spk_version(spk.name)
        upload_one(repo_url, username, password, spk, f"{prefix}/{spk.name}", version)


if __name__ == "__main__":
    main()
