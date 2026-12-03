/**
 * Cloudflare Worker: Serverless HTTPS Synology DSM 7 Package Source
 *
 * Bridges Synology Package Center POST/GET requests to the static catalog.json
 * published on GitHub Pages and optionally proxies SPK downloads from GitHub Releases.
 */

const X86_64_PLATFORMS = new Set([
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
]);

const ARMV8_PLATFORMS = new Set([
  "armv8",
  "aarch64",
  "arm64",
  "armada37xx",
  "rtd1296",
  "rtd1619",
  "rtd1619b",
]);

function normalizeArch(arch) {
  const a = (arch || "").trim().toLowerCase();
  if (X86_64_PLATFORMS.has(a)) return "x86_64";
  if (ARMV8_PLATFORMS.has(a)) return "armv8";
  return a;
}

function archMatches(pkgArch, queryArch) {
  if (!queryArch) return true;
  const tokens = (pkgArch || "")
    .split(/[\s,]+/)
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  if (tokens.length === 0 || tokens.includes("noarch")) return true;
  const q = queryArch.trim().toLowerCase();
  if (tokens.includes(q)) return true;
  const normQ = normalizeArch(q);
  return tokens.some((t) => normalizeArch(t) === normQ);
}

function majorMatches(osMinVer, major) {
  if (!osMinVer || !major) return true;
  const reqMajor = parseInt(String(osMinVer).split(".")[0], 10);
  const clientMajor = parseInt(String(major), 10);
  if (Number.isNaN(reqMajor) || Number.isNaN(clientMajor)) return true;
  return clientMajor >= reqMajor;
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function fetchCatalog(catalogUrl) {
  const resp = await fetch(catalogUrl, {
    headers: { "User-Agent": "funspk-worker/1.0" },
    cf: { cacheTtl: 300, cacheEverything: true },
  });
  if (!resp.ok) {
    throw new Error(`Failed to fetch catalog (${resp.status}): ${catalogUrl}`);
  }
  return resp.json();
}

function rewritePackageUrls(pkg, origin, downloadSource, proxyDownload, allowedPrefix) {
  const copy = { ...pkg };
  if (downloadSource === "cnb" && copy.cnb_link) {
    copy.link = copy.cnb_link;
    return copy;
  }
  const ghLink = copy.github_link || copy.link || "";
  if (proxyDownload && ghLink && ghLink.startsWith(allowedPrefix)) {
    copy.link = `${origin}/download?url=${encodeURIComponent(ghLink)}`;
  } else if (ghLink) {
    copy.link = ghLink;
  }
  return copy;
}

async function handleDownloadProxy(request, url, allowedPrefix) {
  const target = url.searchParams.get("url") || "";
  if (!target.startsWith(allowedPrefix)) {
    return new Response("Forbidden download target", { status: 403 });
  }
  const upstream = await fetch(target, {
    headers: { "User-Agent": "funspk-worker/1.0" },
    redirect: "follow",
  });
  if (!upstream.ok) {
    return new Response(`Upstream error: ${upstream.status}`, { status: upstream.status });
  }
  const headers = new Headers(upstream.headers);
  headers.set("Cache-Control", "public, max-age=86400");
  return new Response(upstream.body, {
    status: upstream.status,
    headers,
  });
}

function renderHtml(origin, siteName, catalogUrl, packages) {
  const rows = packages
    .map((p) => {
      const thumb = Array.isArray(p.thumbnail) && p.thumbnail[0] ? p.thumbnail[0] : "";
      const icon = thumb
        ? `<img src="${escapeHtml(thumb)}" width="36" height="36" style="border-radius:8px;vertical-align:middle;margin-right:10px">`
        : "";
      const sizeMb = ((p.size || 0) / 1024 / 1024).toFixed(2);
      return `<tr>
        <td>${icon}<strong>${escapeHtml(p.dname || p.package)}</strong></td>
        <td><code>${escapeHtml(p.version)}</code></td>
        <td><code>${escapeHtml(p.arch)}</code></td>
        <td>${sizeMb} MB</td>
        <td><a href="${escapeHtml(p.link)}">下载 SPK</a></td>
      </tr>`;
    })
    .join("\n");

  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${escapeHtml(siteName)}</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; max-width: 880px; margin: 40px auto; padding: 0 20px; color: #1f2937; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 4px; }
    .box { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px 20px; margin: 16px 0; }
    table { width: 100%; border-collapse: collapse; margin-top: 16px; }
    th, td { border-bottom: 1px solid #e5e7eb; padding: 12px 8px; text-align: left; }
  </style>
</head>
<body>
  <h1>${escapeHtml(siteName)}</h1>
  <div class="box">
    <div><strong>群晖 DSM 7 套件源地址（直接复制填入套件中心 → 设置 → 套件来源）：</strong></div>
    <p><code>${escapeHtml(origin)}/</code> &nbsp; | &nbsp; <a href="/api/packages">JSON 接口</a> &nbsp; | &nbsp; <a href="${escapeHtml(catalogUrl)}">catalog.json</a></p>
  </div>
  <table>
    <thead><tr><th>套件</th><th>版本</th><th>架构</th><th>大小</th><th>下载</th></tr></thead>
    <tbody>${rows || "<tr><td colspan='5'>暂无套件</td></tr>"}</tbody>
  </table>
</body>
</html>`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const catalogUrl = (env && env.CATALOG_URL) || "https://farfarfun.github.io/funspk/catalog.json";
    const allowedPrefix =
      (env && env.ALLOWED_DOWNLOAD_PREFIX) || "https://github.com/farfarfun/funspk/releases/download/";
    const downloadSource = String((env && env.DOWNLOAD_SOURCE) ?? "cnb").trim().toLowerCase();
    const proxyDownload = String((env && env.PROXY_DOWNLOAD) ?? "true").toLowerCase() === "true";
    const siteName = (env && env.SITE_NAME) || "funspk 群晖自建套件源";

    if (url.pathname === "/download") {
      return handleDownloadProxy(request, url, allowedPrefix);
    }

    const params = new URLSearchParams(url.search);
    if (request.method === "POST") {
      const bodyText = await request.text();
      const form = new URLSearchParams(bodyText);
      for (const [k, v] of form.entries()) {
        if (!params.has(k)) params.set(k, v);
      }
    }

    const arch = params.get("arch") || "";
    const major = params.get("major") || "";
    const format = (params.get("format") || "").toLowerCase();
    const accept = request.headers.get("Accept") || "";
    const ua = (request.headers.get("User-Agent") || "").toLowerCase();

    const isSynoRequest =
      request.method === "POST" ||
      url.pathname === "/api/packages" ||
      url.pathname === "/index.json" ||
      format === "json" ||
      Boolean(arch) ||
      Boolean(major) ||
      params.has("unique") ||
      params.has("package_update_channel") ||
      ua.includes("synology") ||
      !accept.includes("text/html");

    let catalog;
    try {
      catalog = await fetchCatalog(catalogUrl);
    } catch (err) {
      return new Response(JSON.stringify({ error: String(err), packages: [] }), {
        status: 502,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      });
    }

    const rawPackages = Array.isArray(catalog.packages) ? catalog.packages : [];
    const packages = rawPackages.map((p) =>
      rewritePackageUrls(p, url.origin, downloadSource, proxyDownload, allowedPrefix)
    );

    if (isSynoRequest) {
      const matched = packages.filter(
        (p) => archMatches(p.arch, arch) && majorMatches(p.os_min_ver, major)
      );
      return new Response(JSON.stringify({ packages: matched }, null, 2), {
        status: 200,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      });
    }

    return new Response(renderHtml(url.origin, siteName, catalogUrl, packages), {
      status: 200,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    });
  },
};
