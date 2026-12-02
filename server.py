#!/usr/bin/env python3
"""Zero-dependency Synology DSM 7 SPK package source server."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tarfile
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
SPK_DIR = Path(os.environ.get("SPK_DIR", BASE_DIR / "dist"))
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8765"))
PUBLIC_BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")
SITE_NAME = os.environ.get("SITE_NAME", "funspk 群晖自建套件源")

X86_64_PLATFORMS = {
    "x86_64",
    "x64",
    "amd64",
    "apollolake",
    "avoton",
    "braswell",
    "broadwell",
    "broadwellnk",
    "broadwellnkv2",
    "broadwellntbap",
    "bromolow",
    "cedarview",
    "denverton",
    "epyc7002",
    "geminilake",
    "grantley",
    "kvmx64",
    "purley",
    "r1000",
    "v1000",
}

ARMV8_PLATFORMS = {
    "armv8",
    "aarch64",
    "arm64",
    "armada37xx",
    "rtd1296",
    "rtd1619",
    "rtd1619b",
}


@dataclass
class SpkEntry:
    filename: str
    path: Path
    mtime: float
    size: int
    md5: str
    info: dict[str, str]
    icon_72: bytes | None
    icon_256: bytes | None


_CACHE: dict[str, SpkEntry] = {}


def parse_info(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        result[key] = val
    return result


def compute_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_spk(path: Path) -> SpkEntry:
    st = path.stat()
    cached = _CACHE.get(path.name)
    if cached and cached.mtime == st.st_mtime and cached.size == st.st_size:
        return cached

    info: dict[str, str] = {}
    icon_72: bytes | None = None
    icon_256: bytes | None = None

    with tarfile.open(path, "r:*") as tf:
        for member in tf.getmembers():
            name = member.name.lstrip("./")
            if name == "INFO":
                f = tf.extractfile(member)
                if f:
                    info = parse_info(f.read().decode("utf-8", errors="replace"))
            elif name == "PACKAGE_ICON.PNG":
                f = tf.extractfile(member)
                if f:
                    icon_72 = f.read()
            elif name == "PACKAGE_ICON_256.PNG":
                f = tf.extractfile(member)
                if f:
                    icon_256 = f.read()

    entry = SpkEntry(
        filename=path.name,
        path=path,
        mtime=st.st_mtime,
        size=st.st_size,
        md5=compute_md5(path),
        info=info,
        icon_72=icon_72,
        icon_256=icon_256,
    )
    _CACHE[path.name] = entry
    return entry


def scan_packages() -> list[SpkEntry]:
    if not SPK_DIR.exists():
        return []
    entries: list[SpkEntry] = []
    present: set[str] = set()
    for p in sorted(SPK_DIR.glob("*.spk")):
        present.add(p.name)
        try:
            entries.append(load_spk(p))
        except Exception as exc:
            print(f"[warn] failed to parse {p.name}: {exc}")
    for stale in list(_CACHE.keys()):
        if stale not in present:
            _CACHE.pop(stale, None)
    return entries


def normalize_arch(arch: str) -> str:
    a = arch.strip().lower()
    if a in X86_64_PLATFORMS:
        return "x86_64"
    if a in ARMV8_PLATFORMS:
        return "armv8"
    return a


def arch_matches(spk_arch_field: str, query_arch: str) -> bool:
    if not query_arch:
        return True
    spk_arches = {t.strip().lower() for t in re.split(r"[\s,]+", spk_arch_field) if t.strip()}
    if not spk_arches or "noarch" in spk_arches:
        return True
    q = query_arch.strip().lower()
    if q in spk_arches:
        return True
    norm_q = normalize_arch(q)
    norm_spk = {normalize_arch(a) for a in spk_arches}
    return norm_q in norm_spk


def major_matches(os_min_ver: str, major: str) -> bool:
    if not os_min_ver or not major:
        return True
    try:
        req_major = int(os_min_ver.split(".")[0])
        client_major = int(major)
        return client_major >= req_major
    except ValueError:
        return True


def build_package_json(entry: SpkEntry, base_url: str) -> dict[str, Any]:
    info = entry.info
    pkg_id = info.get("package", entry.path.stem)
    thumbnails: list[str] = []
    if entry.icon_72:
        thumbnails.append(f"{base_url}/icons/{quote(entry.filename)}/72.png")
    if entry.icon_256:
        thumbnails.append(f"{base_url}/icons/{quote(entry.filename)}/256.png")

    return {
        "package": pkg_id,
        "version": info.get("version", "1.0.0-1"),
        "dname": info.get("displayname", pkg_id),
        "desc": info.get("description", ""),
        "link": f"{base_url}/spk/{quote(entry.filename)}",
        "md5": entry.md5,
        "size": entry.size,
        "thumbnail": thumbnails,
        "distributor": info.get("distributor", "funspk"),
        "maintainer": info.get("maintainer", "funspk"),
        "maintainer_url": info.get("maintainer_url", ""),
        "os_min_ver": info.get("os_min_ver", "7.0-40000"),
        "qinst": True,
        "qstart": True,
        "qupgrade": True,
        "start": True,
        "depsers": None,
        "deppkgs": None,
        "conflictpkgs": None,
        "changelog": info.get("changelog", ""),
    }


class SpkHandler(BaseHTTPRequestHandler):
    server_version = "funspk/0.1"

    def _base_url(self) -> str:
        if PUBLIC_BASE_URL:
            return PUBLIC_BASE_URL
        proto = self.headers.get("X-Forwarded-Proto", "http")
        host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or f"127.0.0.1:{PORT}"
        return f"{proto}://{host}"

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, body: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle_catalog(self, params: dict[str, list[str]], force_json: bool = False) -> None:
        arch = (params.get("arch") or [""])[0]
        major = (params.get("major") or [""])[0]
        fmt = (params.get("format") or [""])[0].lower()
        accept = self.headers.get("Accept", "")
        ua = self.headers.get("User-Agent", "").lower()

        is_syno = (
            force_json
            or fmt == "json"
            or bool(arch)
            or bool(major)
            or "unique" in params
            or "package_update_channel" in params
            or "synology" in ua
            or ("text/html" not in accept)
        )

        entries = scan_packages()
        base_url = self._base_url()

        if is_syno:
            matched = [
                build_package_json(e, base_url)
                for e in entries
                if arch_matches(e.info.get("arch", ""), arch)
                and major_matches(e.info.get("os_min_ver", ""), major)
            ]
            self._send_json({"packages": matched})
            return

        rows = []
        for e in entries:
            info = e.info
            icon_tag = (
                f'<img src="/icons/{quote(e.filename)}/72.png" width="40" height="40" style="border-radius:8px;vertical-align:middle;margin-right:10px">'
                if e.icon_72
                else ""
            )
            rows.append(
                f"<tr>"
                f"<td>{icon_tag}<strong>{html.escape(info.get('displayname', e.filename))}</strong></td>"
                f"<td>{html.escape(info.get('version', '-'))}</td>"
                f"<td><code>{html.escape(info.get('arch', '-'))}</code></td>"
                f"<td>{e.size / 1024 / 1024:.2f} MB</td>"
                f"<td><a href='/spk/{quote(e.filename)}'>下载 SPK</a></td>"
                f"</tr>"
            )

        table_body = "\n".join(rows) or "<tr><td colspan='5'>dist/ 目录下暂无 .spk 文件</td></tr>"
        page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html.escape(SITE_NAME)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 860px; margin: 40px auto; padding: 0 20px; color: #222; }}
  code, pre {{ background: #f4f5f7; padding: 2px 6px; border-radius: 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 20px; }}
  th, td {{ border-bottom: 1px solid #e5e7eb; padding: 12px 8px; text-align: left; }}
  .box {{ background: #f8fafc; border: 1px solid #e2e8f0; padding: 14px 16px; border-radius: 8px; margin: 16px 0; }}
</style>
</head>
<body>
  <h1>{html.escape(SITE_NAME)}</h1>
  <div class="box">
    <div><strong>群晖套件源地址（DSM 7 请通过反代配 HTTPS）：</strong></div>
    <p><code>{html.escape(base_url)}/</code> &nbsp; | &nbsp; <a href="/api/packages">查看 JSON 接口</a></p>
  </div>
  <table>
    <thead><tr><th>套件</th><th>版本</th><th>架构</th><th>大小</th><th>操作</th></tr></thead>
    <tbody>{table_body}</tbody>
  </table>
</body>
</html>"""
        self._send_html(page)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path in ("/", "/index.json", "/spk"):
            self._handle_catalog(params, force_json=(path == "/index.json"))
            return

        if path == "/api/packages":
            self._handle_catalog(params, force_json=True)
            return

        if path.startswith("/spk/"):
            filename = unquote(path[len("/spk/"):])
            if "/" in filename or ".." in filename:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            target = (SPK_DIR / filename).resolve()
            if not target.exists() or target.parent != SPK_DIR.resolve():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(target.stat().st_size))
            self.end_headers()
            with open(target, "rb") as f:
                while True:
                    chunk = f.read(1024 * 256)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            return

        if path.startswith("/icons/"):
            parts = path[len("/icons/"):].split("/")
            if len(parts) != 2:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            filename = unquote(parts[0])
            size_file = parts[1]
            entries = {e.filename: e for e in scan_packages()}
            entry = entries.get(filename)
            if not entry:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            icon = entry.icon_256 if size_file == "256.png" else entry.icon_72
            if not icon:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(icon)))
            self.end_headers()
            self.wfile.write(icon)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 0:
            body = self.rfile.read(min(length, 65536)).decode("utf-8", errors="replace")
            for k, v in parse_qs(body).items():
                params.setdefault(k, v)
        self._handle_catalog(params, force_json=True)


def main() -> None:
    SPK_DIR.mkdir(parents=True, exist_ok=True)
    pkgs = scan_packages()
    print(f"Starting {SITE_NAME} on http://{HOST}:{PORT} (serving {len(pkgs)} SPK files from {SPK_DIR})")
    server = ThreadingHTTPServer((HOST, PORT), SpkHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")


if __name__ == "__main__":
    main()
