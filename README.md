# 税个好觉🥕 · 小红书财税知识库（含每 24 小时自动同步流水线）

## 目录结构
- `index.html`：独立站前端（含完整 Design System、两级税种导航、即时搜索与每篇红色原帖直达按钮）
- `notes.json`：结构化小红书笔记数据与最近同步时间
- `sync_xhs.py`：小红书内容拉取与五大税种一级/二级自动归类脚本
- `.github/workflows/sync-xhs-daily.yml`：GitHub Actions 每 24 小时（北京时间每天 09:00）自动同步定时任务
- `DESIGN_SYSTEM.md`：全站色彩、字号、行距与交互规范文档

## 开启每 24 小时自动同步（3 步）
1. 将本目录文件推送到你的 GitHub 仓库，并在仓库 Settings -> Pages 开启静态站点部署（或绑定自定义域名）。
2. 在仓库 `Settings -> Secrets and variables -> Actions` 中配置数据源 Secret（二选一）：
   - `XHS_RSS_URL`：你的自建 RSSHub 订阅地址（如 `https://你的域名/xiaohongshu/user/69b9663c000000003301e646/notes`）
   - 或 `XHS_FEED_JSON_URL`：你的飞书多维表格 / Notion 公开 JSON 源地址
   - （可选）`LLM_API_URL` + `LLM_API_KEY` + `LLM_MODEL`：开启大模型精准摘要与归类
3. GitHub Actions 将每 24 小时自动抓取新增小红书笔记、归类写入 `notes.json` 并上线；点击任意卡片红色按钮即可直达对应单篇小红书原帖。
