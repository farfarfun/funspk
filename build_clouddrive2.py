#!/usr/bin/env python3
"""Download latest CloudDrive2 Linux releases and package them as Synology DSM 7 SPKs."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
DIST_DIR = BASE_DIR / "dist"

GITHUB_LATEST_API = "https://api.github.com/repos/cloud-fs/cloud-fs.github.io/releases/latest"

ARCH_MAP = {
    "x86_64": ("x86_64", "x86_64"),
    "armv8": ("aarch64", "armv8"),
}

PRIVILEGE_JSON = json.dumps(
    {
        "defaults": {
            "run-as": "package",
        }
    },
    indent=4,
) + "\n"

START_STOP_STATUS = r"""#!/bin/sh

PACKAGE_NAME="CloudDrive2"
INSTALL_DIR="${SYNOPKG_PKGDEST:-/var/packages/${PACKAGE_NAME}/target}"
VAR_DIR="${SYNOPKG_PKGVAR:-/var/packages/${PACKAGE_NAME}/var}"
PID_FILE="${VAR_DIR}/clouddrive.pid"
LOG_FILE="${VAR_DIR}/clouddrive.log"
DAEMON="${INSTALL_DIR}/clouddrive"

is_running() {
    if [ -f "${PID_FILE}" ]; then
        PID=$(cat "${PID_FILE}" 2>/dev/null)
        if [ -n "${PID}" ] && [ -d "/proc/${PID}" ]; then
            return 0
        fi
    fi
    return 1
}

start_daemon() {
    mkdir -p "${VAR_DIR}"
    export CLOUDDRIVE_HOME="${VAR_DIR}"
    cd "${INSTALL_DIR}" || exit 1
    nohup "${DAEMON}" >> "${LOG_FILE}" 2>&1 &
    echo $! > "${PID_FILE}"
    sleep 1
    if is_running; then
        return 0
    fi
    return 1
}

stop_daemon() {
    if ! is_running; then
        rm -f "${PID_FILE}"
        return 0
    fi
    PID=$(cat "${PID_FILE}")
    kill -15 "${PID}" 2>/dev/null
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        if ! is_running; then
            break
        fi
        sleep 1
    done
    if is_running; then
        kill -9 "${PID}" 2>/dev/null
    fi
    rm -f "${PID_FILE}"
    return 0
}

case "$1" in
    start)
        if is_running; then
            exit 0
        fi
        start_daemon
        exit $?
        ;;
    stop)
        stop_daemon
        exit $?
        ;;
    status)
        if is_running; then
            exit 0
        fi
        exit 3
        ;;
    log)
        echo "${LOG_FILE}"
        exit 0
        ;;
    *)
        exit 1
        ;;
esac
"""

NOOP_SCRIPT = """#!/bin/sh
exit 0
"""

POSTINST_SCRIPT = """#!/bin/sh
mkdir -p "${SYNOPKG_PKGVAR}"
exit 0
"""


def fetch_latest_release() -> tuple[str, dict[str, str]]:
    req = urllib.request.Request(
        GITHUB_LATEST_API,
        headers={"User-Agent": "funspk-builder/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = data["tag_name"].lstrip("v")
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    return tag, assets


def download_file(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[cache] {dest.name}")
        return dest

    print(f"[download] {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "funspk-builder/1.0"})
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
        shutil.copyfileobj(resp, f)
    tmp.replace(dest)
    return dest


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_icons(extracted_root: Path, out_dir: Path) -> None:
    candidates = [
        extracted_root / "wwwroot" / "public" / "favicon.png",
        extracted_root / "wwwroot" / "public" / "icon-maskable-512.png",
        extracted_root / "wwwroot" / "public" / "icon-maskable-192.png",
    ]
    src = next((p for p in candidates if p.exists()), None)
    if src is None:
        raise FileNotFoundError("Could not find PNG icon in CloudDrive2 archive")

    try:
        from PIL import Image

        with Image.open(src) as img:
            img = img.convert("RGBA")
            img.resize((72, 72), Image.Resampling.LANCZOS).save(out_dir / "PACKAGE_ICON.PNG", format="PNG")
            img.resize((256, 256), Image.Resampling.LANCZOS).save(out_dir / "PACKAGE_ICON_256.PNG", format="PNG")
    except Exception:
        shutil.copy2(src, out_dir / "PACKAGE_ICON.PNG")
        shutil.copy2(src, out_dir / "PACKAGE_ICON_256.PNG")


def dir_size_kb(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            p = Path(root) / name
            if not p.is_symlink():
                total += p.stat().st_size
    return max(1, (total + 1023) // 1024)


def add_bytes_to_tar(tf: tarfile.TarFile, arcname: str, data: bytes, mode: int = 0o644) -> None:
    ti = tarfile.TarInfo(name=arcname)
    ti.size = len(data)
    ti.mode = mode
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    tf.addfile(ti, io.BytesIO(data))


def build_spk(version: str, build_num: int, syno_arch: str, upstream_archive: Path) -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    spk_version = f"{version}-{build_num}"
    spk_path = DIST_DIR / f"CloudDrive2-{spk_version}-{syno_arch}.spk"

    with tempfile.TemporaryDirectory(prefix="funspk_") as tmpdir:
        tmp = Path(tmpdir)
        extract_dir = tmp / "extracted"
        extract_dir.mkdir()

        with tarfile.open(upstream_archive, "r:gz") as tf:
            tf.extractall(extract_dir)

        roots = [p for p in extract_dir.iterdir() if p.is_dir()]
        app_root = roots[0] if len(roots) == 1 else extract_dir

        binary = app_root / "clouddrive"
        if not binary.exists():
            raise FileNotFoundError(f"clouddrive binary not found in {app_root}")
        binary.chmod(0o755)

        extract_kb = dir_size_kb(app_root)

        # Build package.tgz containing binary + wwwroot at archive root
        package_tgz = tmp / "package.tgz"
        with tarfile.open(package_tgz, "w:gz", format=tarfile.GNU_FORMAT) as tf:
            for item in sorted(app_root.iterdir()):
                tf.add(item, arcname=item.name)

        pkg_checksum = md5_file(package_tgz)

        # Prepare icons
        icons_dir = tmp / "icons"
        icons_dir.mkdir()
        make_icons(app_root, icons_dir)

        info_text = "\n".join(
            [
                'package="CloudDrive2"',
                f'version="{spk_version}"',
                'os_min_ver="7.0-40000"',
                f'arch="{syno_arch}"',
                'displayname="CloudDrive2"',
                'description="CloudDrive2 云盘本地挂载工具（DSM 7 自建套件源打包版，默认端口 19798）"',
                'maintainer="funspk"',
                'maintainer_url="https://github.com/cloud-fs/cloud-fs.github.io"',
                'distributor="funspk"',
                'adminport="19798"',
                'adminprotocol="http"',
                'adminurl="/"',
                f'extractsize="{extract_kb}"',
                f'checksum="{pkg_checksum}"',
                'reloadui="yes"',
                'startable="yes"',
            ]
        ) + "\n"

        # Pack final .spk (uncompressed GNU tar, Synology standard)
        with tarfile.open(spk_path, "w", format=tarfile.GNU_FORMAT) as spk:
            add_bytes_to_tar(spk, "INFO", info_text.encode("utf-8"), 0o644)
            spk.add(package_tgz, arcname="package.tgz")
            spk.add(icons_dir / "PACKAGE_ICON.PNG", arcname="PACKAGE_ICON.PNG")
            spk.add(icons_dir / "PACKAGE_ICON_256.PNG", arcname="PACKAGE_ICON_256.PNG")
            add_bytes_to_tar(spk, "conf/privilege", PRIVILEGE_JSON.encode("utf-8"), 0o644)
            add_bytes_to_tar(spk, "scripts/start-stop-status", START_STOP_STATUS.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/preinst", NOOP_SCRIPT.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/postinst", POSTINST_SCRIPT.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/preuninst", NOOP_SCRIPT.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/postuninst", NOOP_SCRIPT.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/preupgrade", NOOP_SCRIPT.encode("utf-8"), 0o755)
            add_bytes_to_tar(spk, "scripts/postupgrade", POSTINST_SCRIPT.encode("utf-8"), 0o755)

    print(f"[built] {spk_path} ({spk_path.stat().st_size / 1024 / 1024:.2f} MB, md5={md5_file(spk_path)})")
    return spk_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build CloudDrive2 Synology DSM 7 SPK packages.")
    parser.add_argument("--arch", nargs="+", default=["x86_64", "armv8"], choices=list(ARCH_MAP.keys()))
    parser.add_argument("--build-num", type=int, default=1)
    args = parser.parse_args()

    version, assets = fetch_latest_release()
    print(f"Latest CloudDrive2 version: {version}")

    for target in args.arch:
        upstream_arch, syno_arch = ARCH_MAP[target]
        asset_name = f"clouddrive-2-linux-{upstream_arch}-{version}.tgz"
        url = assets.get(asset_name)
        if not url:
            raise RuntimeError(f"Asset {asset_name} not found in release v{version}")
        archive = download_file(url, CACHE_DIR / asset_name)
        build_spk(version, args.build_num, syno_arch, archive)


if __name__ == "__main__":
    main()
