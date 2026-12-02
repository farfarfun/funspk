# funspk — 自建群晖 DSM 7 套件源（含 CloudDrive2 自动打包）

零外部依赖的轻量群晖第三方套件源 + CloudDrive2 DSM 7 `.spk` 自动打包脚本。

## 快速使用

### 1. 打包最新版 CloudDrive2（支持 x86_64 与 armv8）

```bash
python3 build_clouddrive2.py
```

本仓库也内置了 GitHub Actions 工作流（`.github/workflows/build-spk.yml`），每天自动检查 CloudDrive2 上游新版并发布 `.spk` 到 GitHub Releases，也可在 Actions 页面手动触发构建。

生成的 `.spk` 文件会保存在 `dist/` 目录，既可以：
- 直接在群晖 **套件中心 → 手动安装** 上传安装；
- 也可以放在 `dist/` 下通过自建套件源下发和更新。

### 2. 启动套件源服务

直接用 Python 启动：

```bash
python3 server.py
```

或使用 Docker Compose：

```bash
docker compose up -d
```

服务默认监听 `http://0.0.0.0:8765`：
- 浏览器打开 `http://<IP>:8765/`：网页查看和直接下载所有 `.spk`
- 群晖套件中心接口（支持 `GET` / `POST`）：`https://<你的域名>/`

### 3. 接入群晖 DSM 7 套件中心

> **重要**：DSM 7 套件中心要求第三方套件源使用 **有效证书的 HTTPS 链接**。

你可以用群晖自带的 **控制面板 → 登录门户 → 高级 → 反向代理服务器**（或 Nginx / Caddy / Cloudflare Tunnel），把 `https://spk.你的域名` 反代到本服务的 `8765` 端口，并设置环境变量 `BASE_URL=https://spk.你的域名`。

然后在群晖 **套件中心 → 设置 → 套件来源 → 新增** 填入：`https://spk.你的域名/`。

### 4. CloudDrive2 套件安装后赋权（DSM 7 FUSE 挂载必做）

DSM 7 禁止第三方 `.spk` 在安装包内直接声明 `root` 权限，因此安装后需在群晖 **任务计划（root 用户）** 或 SSH 执行一次：

```bash
sudo sed -i 's/package/root/g' /var/packages/CloudDrive2/conf/privilege
```

随后在套件中心启动 `CloudDrive2`，浏览器访问 `http://你的群晖IP:19798`。
