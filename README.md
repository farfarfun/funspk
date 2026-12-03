# funspk — 自建群晖 DSM 7 套件源（CloudDrive2 自动打包 + GitHub / CNB 双源）

零外部依赖的群晖第三方套件源方案（**GitHub 主源 + CNB 国内镜像存储 + `farfarfun-web` `/spk` 服务**）：
- **自动构建与发布**：GitHub Actions 每日检查 CloudDrive2 官方最新版，自动打包 DSM 7 `.spk`（`x86_64` / `armv8`）并发布到 **GitHub Releases**（全量主源）。
- **CNB 国内高速镜像**：通过 `funmirror` 自动同步代码、Tag 与最近 5 个版本的 Release 附件到 **CNB (`cnb.cool`)**，国内免鉴权直链满速下载（自动裁剪旧版，控制在 100 GiB 免费额度内）。
- **可选阿里云效国内转发**：配套 `.cnb.yml` 流水线，如需同步到阿里云效私有制品库，由 CNB 国内机房收到新 Tag 后直接转发，彻底避开海外跨国上传抖动。
- **静态目录与图标托管**：自动生成含 `cnb_link` 与 `github_link` 的 `catalog.json`、`index.html` 与图标，发布到 GitHub Pages（`https://farfarfun.github.io/funspk/`）。
- **公网 HTTPS 套件源（`farfarfun-web`）**：已集成在 `farfarfun-web` 的 `/spk` 内置服务中（`https://farfarfun.com/spk`），负责响应群晖套件中心 `POST/GET` 请求、架构匹配，并优先从 CNB 国内回源及本地磁盘缓存预热。
- **也支持独立自托管**：支持直接用 `python3 server.py` 或 Docker Compose 跑在自己的 VPS / 群晖上。

---

## 方案 A：接入 `farfarfun-web` 公网套件源（推荐）

> **为什么需要 `farfarfun-web` 的 `/spk` 服务？**
> 群晖 DSM 7 套件中心向第三方源发送的是 **`POST`** 请求，而 GitHub Pages 仅支持静态 `GET`（收到 `POST` 会返回 `405`）。由 `farfarfun-web` 内置的 `server/services/spk.js` 承接 `/spk`，自动拉取 `catalog.json`，并按 `CNB → 阿里云效（可选）→ GitHub` 顺序回源缓存。

### 1. GitHub 侧（全自动）
GitHub Actions（`.github/workflows/build-spk.yml`）会自动完成：
1. 拉取 CloudDrive2 最新版并打包 `.spk` 到 **GitHub Releases**（同版本已存在时复用已发布资产，保持 MD5 不可变）；
2. 生成含 CNB 国内直链与 GitHub 主链的 `catalog.json` 和网页发布到 **GitHub Pages**：`https://farfarfun.github.io/funspk/`；
3. 配置 Secrets `CNB_TOKEN`（可选 `CNB_ORG`）后，自动调用 `funmirror` 将仓库、Tag 与最近 5 个 Release 同步到 **CNB**；
4. 若同时需要在白名单内同步阿里云效私有制品库，可在 CNB 启用 `.cnb.yml`（国内机房收到新 Tag 后直接拉取 CNB Release 推送阿里云效）。

### 2. 接入群晖 DSM 7 套件中心
打开群晖 **套件中心 → 设置 → 套件来源 → 新增**：
- 名称：`funspk`
- 位置：`https://farfarfun.com/spk`

---

## 方案 B：本地 / VPS / 群晖 Docker 自托管

### 1. 打包最新版 CloudDrive2
```bash
python3 build_clouddrive2.py
```

### 2. 启动套件源服务
```bash
python3 server.py
# 或
docker compose up -d
```

服务默认监听 `http://0.0.0.0:8765`，通过反代（群晖「登录门户 → 反向代理服务器」、Nginx 或 Caddy）配置有效 HTTPS 后接入群晖套件中心（并设置环境变量 `BASE_URL=https://你的域名`）。

---

## CloudDrive2 套件安装后赋权（DSM 7 FUSE 挂载必做）

DSM 7 禁止第三方 `.spk` 在安装包内直接声明 `root` 权限，因此通过套件中心安装后，需在群晖 **任务计划（root 用户）** 或 SSH 执行一次：

```bash
sudo sed -i 's/package/root/g' /var/packages/CloudDrive2/conf/privilege
```

随后在套件中心启动 `CloudDrive2`，浏览器访问 `http://你的群晖IP:19798`。
