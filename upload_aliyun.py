#!/usr/bin/env python3
"""Upload built SPK files to an Aliyun Yunxiao Generic Packages repository (supports chunked upload)."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_REPO_URL = "https://farfarfun-cn-hangzhou.devops.aliyuncs.com/packages/api/protocol/generic/funpackage"
DEFAULT_ORG_ID = "0eb11519-62e3-4f04-a1b0-82f2b5913c53"
CHUNK_SIZE = 2 * 1024 * 1024  # 2 MB per PATCH chunk (reliable across cross-border links)


def parse_spk_version(filename: str) -> str:
    m = re.match(r"^[^-]+-([0-9][0-9A-Za-z._-]*?)-(?:x86_64|armv8|noarch)\.spk$", filename)
    return m.group(1) if m else "1.0.0"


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


def make_auth_header(username: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_repo_parts(repo_url: str, org_id_override: str = "") -> tuple[str, str, str, str]:
    """Return (origin_with_packages_prefix, org_id, repo_id, clean_repo_url)."""
    clean = repo_url.rstrip("/")
    parsed = urlparse(clean)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    segs = [s for s in parsed.path.split("/") if s]
    # Dedicated domain: /packages/api/protocol/generic/{repo}
    if len(segs) == 5 and segs[0] == "packages" and segs[1] == "api" and segs[2] == "protocol":
        repo_id = segs[4]
        org_id = org_id_override or DEFAULT_ORG_ID
        return f"{origin}/packages", org_id, repo_id, clean
    # Classic domain: /api/protocol/{org_id}/generic/{repo}
    if len(segs) == 5 and segs[0] == "api" and segs[1] == "protocol":
        return origin, org_id_override or segs[2], segs[4], clean
    raise ValueError(f"Unsupported Aliyun repo_url format: {repo_url}")


def http_req(
    method: str,
    url: str,
    auth: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = {"Authorization": auth, "User-Agent": "funspk-uploader/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, method=method, data=data, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def remote_exists(repo_url: str, auth: str, remote_path: str, version: str) -> bool:
    clean_path = remote_path.lstrip("/")
    url = f"{repo_url.rstrip('/')}/files/{quote(clean_path, safe='/')}?version={quote(version)}"
    status, _, _ = http_req("HEAD", url, auth, timeout=20)
    return status == 200


def chunked_upload(
    repo_url: str,
    org_id: str,
    auth: str,
    local_file: Path,
    remote_path: str,
    version: str,
    chunk_size: int = CHUNK_SIZE,
) -> None:
    api_base, resolved_org, repo_id, clean_repo = parse_repo_parts(repo_url, org_id)
    uploads_base = f"{api_base}/api/external/repo/{resolved_org}/GENERIC/repos/{repo_id}/blobs/uploads"

    file_size = local_file.stat().st_size
    file_md5 = md5_file(local_file)
    print(f"[aliyun] chunked upload {local_file.name} ({file_size / 1024 / 1024:.2f} MB, md5={file_md5}) -> {remote_path}@{version}")

    # 1. Start upload session
    status, hdrs, body = http_req("POST", uploads_base, auth, data=b"", headers={"Content-Length": "0"}, timeout=30)
    if status not in (201, 202):
        raise RuntimeError(f"start_blob_upload failed ({status}): {body.decode(errors='replace')[:300]}")

    location = hdrs.get("location", "")
    upload_uuid = hdrs.get("package-upload-uuid", "")
    if not location or not upload_uuid:
        raise RuntimeError(f"start_blob_upload missing location/uuid: {hdrs}")
    if location.startswith("/"):
        location = f"{api_base}{location}"

    # 2. PATCH chunks
    with open(local_file, "rb") as f:
        offset = 0
        while offset < file_size:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            end = offset + len(chunk) - 1
            for attempt in range(1, 6):
                try:
                    c_status, _, c_body = http_req(
                        "PATCH",
                        location,
                        auth,
                        data=chunk,
                        headers={
                            "Content-Type": "application/octet-stream",
                            "Content-Range": f"{offset}-{end}",
                            "Content-Length": str(len(chunk)),
                        },
                        timeout=60,
                    )
                    if c_status in (200, 201, 202, 204):
                        break
                    last_err = f"HTTP {c_status}: {c_body.decode(errors='replace')[:200]}"
                except Exception as exc:
                    last_err = str(exc)
                print(f"[aliyun]   chunk [{offset}-{end}] attempt {attempt} failed: {last_err}", flush=True)
                if attempt == 5:
                    raise RuntimeError(f"chunk [{offset}-{end}] failed after 5 attempts: {last_err}")
                time.sleep(2 * attempt)
            offset = end + 1
            print(f"[aliyun]   uploaded {offset / 1024 / 1024:.1f}/{file_size / 1024 / 1024:.1f} MB ({offset * 100.0 / file_size:.1f}%)", flush=True)

    # 3. Trigger async commit
    commit_url = f"{uploads_base}/{upload_uuid}/async-commit?digest={quote(f'md5:{file_md5}')}"
    status, _, body = http_req("POST", commit_url, auth, data=b"", headers={"Content-Length": "0"}, timeout=30)
    if status not in (200, 202):
        raise RuntimeError(f"async-commit failed ({status}): {body.decode(errors='replace')[:300]}")

    # 4. Poll merge status
    merge_url = f"{uploads_base}/{upload_uuid}/merge-status"
    deadline = time.time() + 180
    while True:
        status, m_hdrs, body = http_req("GET", merge_url, auth, timeout=30)
        if status == 200:
            remote_md5 = m_hdrs.get("x-blob-checksum-md5", "")
            if remote_md5 and remote_md5.lower() != file_md5.lower():
                raise RuntimeError(f"merge md5 mismatch: local={file_md5} remote={remote_md5}")
            print("[aliyun]   merge complete")
            break
        if status == 202:
            if time.time() > deadline:
                raise RuntimeError("merge-status poll timed out")
            time.sleep(2)
            continue
        raise RuntimeError(f"merge-status failed ({status}): {body.decode(errors='replace')[:300]}")

    # 5. Associate blob with repo path & version
    clean_path = remote_path.lstrip("/")
    assoc_url = f"{clean_repo}/files/{quote(clean_path, safe='/')}?version={quote(version)}&fileName={quote(local_file.name)}"
    status, _, body = http_req(
        "POST",
        assoc_url,
        auth,
        data=b"",
        headers={
            "x-artlab-checksum-upload": "true",
            "x-artlab-checksum-md5": file_md5,
            "Content-Length": "0",
        },
        timeout=30,
    )
    text = body.decode(errors="replace")
    try:
        payload = json.loads(text) if text else {}
    except json.JSONDecodeError:
        payload = {}
    if payload.get("errorCode") == "300005":
        print(f"[aliyun] already exists, skipping: {clean_path}@{version}")
        return
    if status not in (200, 201) or payload.get("successful") is False:
        raise RuntimeError(f"associate failed ({status}): {text[:300]}")
    print(f"[aliyun] ok (HTTP {status}): {clean_path}@{version}")


def upload_one(repo_url: str, org_id: str, username: str, password: str, local_file: Path, remote_path: str, version: str) -> None:
    auth = make_auth_header(username, password)
    clean_path = remote_path.lstrip("/")
    if remote_exists(repo_url, auth, f"{clean_path}/{local_file.name}", version) or remote_exists(repo_url, auth, clean_path, version):
        print(f"[aliyun] already exists (HEAD 200), skipping: {clean_path}@{version}")
        return
    chunked_upload(repo_url, org_id, auth, local_file, clean_path, version)


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload SPKs to Aliyun Yunxiao Generic repo via chunked upload.")
    parser.add_argument("--dist-dir", default=str(BASE_DIR / "dist"))
    parser.add_argument("--prefix", default=os.environ.get("ALIYUN_PACKAGES_PREFIX", "funspk"))
    parser.add_argument("--repo-name", default="", help="Optional funsecret repo name (e.g. funpackage)")
    parser.add_argument("--repo-url", default=os.environ.get("ALIYUN_PACKAGES_REPO_URL", ""))
    parser.add_argument("--org-id", default=os.environ.get("ALIYUN_PACKAGES_ORG_ID", ""))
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
    spk_files = sorted(dist_dir.glob("*.spk"))
    if not spk_files:
        raise RuntimeError(f"No .spk files found in {dist_dir}")

    for spk in spk_files:
        version = parse_spk_version(spk.name)
        upload_one(repo_url, args.org_id, username, password, spk, f"{prefix}/{spk.name}", version)


if __name__ == "__main__":
    main()
