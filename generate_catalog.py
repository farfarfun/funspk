#!/usr/bin/env python3
"""Generate static GitHub Pages catalog.json, icons, and index.html from built SPK files."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import tarfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

BASE_DIR = Path(__file__).resolve().parent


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


def extract_spk_metadata(spk_path: Path, icons_dir: Path) -> tuple[dict[str, str], list[str]]:
    info: dict[str, str] = {}
    saved_icons: list[str] = []
    icons_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(spk_path, "r:*") as tf:
        for member in tf.getmembers():
            name = member.name.lstrip("./")
            if name == "INFO":
                f = tf.extractfile(member)
                if f:
                    info = parse_info(f.read().decode("utf-8", errors="replace"))
            elif name == "PACKAGE_ICON.PNG":
                f = tf.extractfile(member)
                if f:
                    out = icons_dir / f"{spk_path.stem}-72.png"
                    out.write_bytes(f.read())
                    saved_icons.append(out.name)
            elif name == "PACKAGE_ICON_256.PNG":
                f = tf.extractfile(member)
                if f:
                    out = icons_dir / f"{spk_path.stem}-256.png"
                    out.write_bytes(f.read())
                    saved_icons.append(out.name)

    return info, saved_icons


def fetch_existing_catalog(url: str) -> list[dict[str, Any]]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "funspk-catalog/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("packages"), list):
                return data["packages"]
    except Exception:
        pass
    return []


def render_html(site_name: str, repo: str, pages_url: str, packages: list[dict[str, Any]], updated_at: str) -> str:
    rows = []
    for p in packages:
        thumb = (p.get("thumbnail") or [""])[0]
        icon_tag = (
            f'<img src="{html.escape(thumb)}" width="40" height="40" style="border-radius:8px;vertical-align:middle;margin-right:10px">'
            if thumb
            else ""
        )
        size_mb = p.get("size", 0) / 1024 / 1024
        cnb_link = p.get("cnb_link", "")
        gh_link = p.get("link", "#")
        if cnb_link:
            dl_cell = (
                f'<a href="{html.escape(cnb_link)}">国内下载 (CNB)</a>'
                f' &nbsp;|&nbsp; <a href="{html.escape(gh_link)}">GitHub</a>'
            )
        else:
            dl_cell = f'<a href="{html.escape(gh_link)}">下载 SPK</a>'
        rows.append(
            f"<tr>"
            f"<td>{icon_tag}<strong>{html.escape(p.get('dname', p.get('package', '')))}</strong></td>"
            f"<td><code>{html.escape(p.get('version', '-'))}</code></td>"
            f"<td><code>{html.escape(p.get('arch', '-'))}</code></td>"
            f"<td>{size_mb:.2f} MB</td>"
            f"<td>{dl_cell}</td>"
            f"</tr>"
        )

    tbody = "\n".join(rows) or "<tr><td colspan='5'>暂无套件</td></tr>"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(site_name)}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 900px; margin: 40px auto; padding: 0 20px; color: #1f2937; line-height: 1.6; }}
    code {{ background: #f3f4f6; padding: 2px 6px; border-radius: 4px; font-size: 0.92em; }}
    .card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px 20px; margin: 18px 0; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 16px; }}
    th, td {{ border-bottom: 1px solid #e5e7eb; padding: 12px 8px; text-align: left; }}
    a {{ color: #2563eb; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .muted {{ color: #6b7280; font-size: 0.9em; }}
  </style>
</head>
<body>
  <h1>{html.escape(site_name)}</h1>
  <div class="card">
    <div><strong>仓库地址：</strong><a href="https://github.com/{html.escape(repo)}">github.com/{html.escape(repo)}</a></div>
    <div><strong>静态目录索引：</strong><a href="{html.escape(pages_url)}/catalog.json"><code>{html.escape(pages_url)}/catalog.json</code></a></div>
    <div class="muted" style="margin-top:8px;">
      提示：群晖 DSM 7 套件中心请求源时使用 <code>POST</code> 方法，GitHub Pages 仅支持静态 <code>GET</code>。
      请在群晖套件中心直接接入 <code>https://farfarfun.com/spk</code>（由 <code>farfarfun-web</code> 内置套件源提供，优先从 CNB 国内回源），或直接点击下方链接下载 SPK 手动安装。
    </div>
  </div>
  <table>
    <thead><tr><th>套件</th><th>版本</th><th>架构</th><th>大小</th><th>下载</th></tr></thead>
    <tbody>{tbody}</tbody>
  </table>
  <p class="muted" style="margin-top:24px;">Last updated: {html.escape(updated_at)}</p>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate static catalog.json and GitHub Pages site for funspk.")
    parser.add_argument("--dist-dir", default=str(BASE_DIR / "dist"))
    parser.add_argument("--out-dir", default=str(BASE_DIR / "site"))
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "farfarfun/funspk"))
    parser.add_argument("--tag", required=True, help="GitHub release tag where SPK assets are uploaded")
    parser.add_argument("--pages-url", default="", help="Base URL of GitHub Pages, e.g. https://farfarfun.github.io/funspk")
    parser.add_argument("--site-name", default="funspk 群晖自建套件源")
    parser.add_argument(
        "--cnb-repo",
        default=os.environ.get("CNB_REPO", ""),
        help="CNB mirror repository (e.g. farfarfun/funspk); defaults to --repo when empty",
    )
    parser.add_argument("--no-cnb", action="store_true", help="Do not emit cnb_link entries")
    parser.add_argument("--aliyun-prefix", default="funspk", help="Remote path prefix inside Aliyun Generic repo")
    parser.add_argument("--merge-existing", action="store_true", help="Merge with existing catalog.json on GitHub Pages")
    args = parser.parse_args()

    owner, repo_name = args.repo.split("/", 1)
    cnb_repo = "" if args.no_cnb else (args.cnb_repo or args.repo).strip("/")
    pages_url = (args.pages_url or f"https://{owner}.github.io/{repo_name}").rstrip("/")
    dist_dir = Path(args.dist_dir)
    out_dir = Path(args.out_dir)
    icons_dir = out_dir / "icons"
    out_dir.mkdir(parents=True, exist_ok=True)

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    if args.merge_existing:
        for existing in fetch_existing_catalog(f"{pages_url}/catalog.json"):
            key = (existing.get("package", ""), existing.get("arch", ""))
            if key[0]:
                merged[key] = existing

    for spk_path in sorted(dist_dir.glob("*.spk")):
        info, saved_icons = extract_spk_metadata(spk_path, icons_dir)
        pkg_id = info.get("package", spk_path.stem)
        arch = info.get("arch", "noarch")
        download_url = f"https://github.com/{args.repo}/releases/download/{quote(args.tag)}/{quote(spk_path.name)}"
        cnb_url = (
            f"https://cnb.cool/{cnb_repo}/-/releases/download/{quote(args.tag)}/{quote(spk_path.name)}"
            if cnb_repo
            else ""
        )
        thumbnails = [f"{pages_url}/icons/{quote(name)}" for name in saved_icons]

        entry = {
            "package": pkg_id,
            "version": info.get("version", "1.0.0-1"),
            "dname": info.get("displayname", pkg_id),
            "desc": info.get("description", ""),
            "arch": arch,
            "os_min_ver": info.get("os_min_ver", "7.0-40000"),
            "link": download_url,
            "github_link": download_url,
            "cnb_link": cnb_url,
            "md5": compute_md5(spk_path),
            "size": spk_path.stat().st_size,
            "thumbnail": thumbnails,
            "distributor": info.get("distributor", "funspk"),
            "maintainer": info.get("maintainer", "funspk"),
            "maintainer_url": info.get("maintainer_url", f"https://github.com/{args.repo}"),
            "qinst": True,
            "qstart": True,
            "qupgrade": True,
            "start": True,
            "depsers": None,
            "deppkgs": None,
            "conflictpkgs": None,
            "changelog": info.get("changelog", ""),
            "filename": spk_path.name,
            "aliyun_path": f"{args.aliyun_prefix.strip('/')}/{spk_path.name}",
        }
        merged[(pkg_id, arch)] = entry

    packages = sorted(merged.values(), key=lambda x: (x.get("package", ""), x.get("arch", "")))
    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    catalog = {
        "updated_at": updated_at,
        "repository": args.repo,
        "packages": packages,
    }
    (out_dir / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(
        render_html(args.site_name, args.repo, pages_url, packages, updated_at),
        encoding="utf-8",
    )
    print(f"[catalog] generated {out_dir / 'catalog.json'} with {len(packages)} package(s)")


if __name__ == "__main__":
    main()
