<div align="center">

# ⏳ use-or-lose

**一个会过期的收藏夹机器人。收藏 7 天后追问你：看完、扔掉，还是再拖一次。**

*收藏夹本质上是焦虑的安慰剂——“存下来了，等于我学过了”。*  
*所以，它应该会过期。*

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Feishu](https://img.shields.io/badge/Feishu-Bot-3370FF?style=flat-square)
![Telegram](https://img.shields.io/badge/Telegram-Bot-26A5E4?style=flat-square&logo=telegram&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

<br/><br/>

<img src="assets/cover_16x9.png" alt="use-or-lose cover" width="760" />

<br/>

<img src="assets/preview.gif" alt="use-or-lose demo preview" width="760" />

</div>

---

## 为什么做这个？

你在抖音、小红书、B 站里收藏了几百条攻略和干货。每次点收藏时想的都是“过段时间认真看”，但“过段时间”从来没来过。

**use-or-lose** 不帮你做 AI 总结，也不帮你建庞大的知识库。它只做一件反常识的事：

> **给每条收藏加上保质期。不惩罚你，只是让拖延越来越不划算。**

- **会过期**：存进来 7 天后，机器人主动来找你做决定；24 小时不理，自动销毁。
- **没有回收站**：扔掉和过期的东西直接消失。真正重要的内容，你会再遇到的。
- **住在聊天工具里**：不用装新 App，不用打开网页。随手转发链接，7 天后像朋友一样来追问你。

---

## 核心循环

```mermaid
flowchart LR
    A["发一条链接"] --> B["收下 + 一键打标签<br/>倒计时 7 天"]
    B --> C["到期追问卡片"]
    C -->|"✅ 看完了"| D["归档留存"]
    C -->|"🗑 不要了"| E["直接销毁"]
    C -->|"24h 不理"| F["💨 自动过期"]
    C -->|"📌 留下（延迟解锁）"| B
```

### 「留下」越来越难

| 第几次追问 | 「留下」按钮 | 额外门槛 | 机器人的语气 |
| :---: | :---: | --- | --- |
| **第 1 次** | 5 秒后解锁 | 无 | “到期了，点开看一眼，再决定它的命运。” |
| **第 2 次** | 30 秒后解锁 | 等待更久 | “又是它，你已经放过它一次了。” |
| **第 3 次** | 30 秒后解锁 | **必须写一句理由** | “第三次了。用一句话告诉我，为什么还需要它？” |
| **第 4 次+** | 30 秒后解锁 | **引用你上次的理由** | “上次你说「…」。要么现在看完，要么放过自己。” |

---

## 产品特性

- **零公网门槛**：飞书走 WebSocket 长连接、Telegram 走长轮询。**不需要公网 IP、不需要域名、不需要配 HTTPS**，NAS、树莓派、旧电脑或任意 VPS 都能直接跑。
- **收下即分类**：转发抖音 / 小红书 / B 站 / 公众号链接，自动清洗口令文案、提取标题，并弹出预设分类按钮（面经 / 简历 / 技巧 / 行业 / 其他），一点归类。
- **装在飞书里的极简小软件**：
  - 底部 3 个菜单：**📚 我的收藏** / **✅ 已归档** / **🧰 更多**（抽屉收进战绩、同步与账号授权）
  - 全套飞书卡片 JSON 2.0：左右分栏手风琴展开、2×2 等宽追问按钮、按分类筛选、翻页，所有操作原地刷新不刷屏
  - **零卡片配置**：所有卡片样式全部由代码动态生成，不需要在飞书后台搭建任何卡片模板
- **抖音 & B 站原生收藏夹自动同步**：
  - **抖音**：接入字节官方 [`douyin-open-cli`](https://developer.open-douyin.com/)，发 `/douyin` 扫码一次，原生点 ⭐ 每分钟自动增量同步。
  - **B 站**：纯 HTTPS 接口（零重型依赖），发 `/bili` 扫码一次，**收藏夹 + 稍后再看**每分钟自动增量同步，并自动拉取**官方/AI 字幕**——拖到第 3 次追问时由 DeepSeek 压成 30 秒精华版！
  - 随时发 `/sync` 手动触发一次全平台同步。
- **品味完全可定制**：产品节奏全部集中在 `.env`，所有文案集中在 [`app/messages.py`](app/messages.py)，改人设不用碰业务逻辑。

---

## 快速部署（3 分钟）

### 方式一：Docker Compose（推荐）

```bash
git clone https://github.com/Liu-YuChen0906/use_or_lose.git
cd use_or_lose
cp .env.example .env
# 编辑 .env，填入飞书或 Telegram 凭证
docker compose up -d
```

SQLite 数据保存在 `./data/saves.db`，升级代码不丢数据。

### 方式二：源码运行（适合二开）

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/Liu-YuChen0906/use_or_lose.git
cd use_or_lose
cp .env.example .env
uv sync
uv run python main.py feishu     # 运行飞书版
# uv run python main.py telegram # 或运行 Telegram 版
```

> **自测小技巧**：第一次部署可以把 `.env` 里的 `EXPIRE_SECONDS=60`、`GRACE_SECONDS=120`、`TICK_SECONDS=5`，一分钟就能完整体验一轮。

---

## 申请机器人凭证

<details>
<summary><b>飞书机器人配置指南（推荐，10 分钟）</b></summary>

1. 打开 [飞书开放平台](https://open.feishu.cn/app) → **创建企业自建应用**（个人版飞书免费可用，无需企业资质）
2. **添加应用能力** → 添加 **机器人**
3. **权限管理** → 开通以下 4 项**应用身份权限**（均免审）：
   - `im:message`（获取与发送单聊、群组消息）
   - `im:message.p2p_msg:readonly`（读取用户发给机器人的单聊消息）
   - `im:message:send_as_bot`（以应用的身份发消息）
   - `im:resource`（获取与上传图片或文件资源，用于发送平台登录二维码）
4. **凭证与基础信息** → 复制 `App ID` 和 `App Secret` 填入 `.env`
5. **先启动程序**（`docker compose up -d` 或 `uv run python main.py feishu`），确保长连接在线
6. **事件与回调**：
   - 事件配置 → 选 **使用长连接接收事件** → 添加事件：
     - `接收消息` (`im.message.receive_v1`)
     - `机器人自定义菜单事件` (`application.bot.menu_v6`)
   - 回调配置 → 选 **使用长连接接收回调** → 添加回调：
     - `卡片回传交互` (`card.action.trigger`)
7. **应用能力 → 机器人 → 机器人自定义菜单** → 开启并配置 3 个一级菜单（响应方式均为「推送事件」）：
   - `📚 我的收藏` → 菜单标识 `menu_list`
   - `✅ 已归档` → 菜单标识 `menu_archived`
   - `🧰 更多`（抽屉菜单，添加以下 4 个子菜单）：
     - `📊 收藏战绩` → 菜单标识 `menu_stats`
     - `📕 同步小红书` → 菜单标识 `menu_sync_xhs`
     - `🔄 同步抖音/B站` → 菜单标识 `menu_sync_all`
     - `⚙️ 账号授权` → 菜单标识 `menu_accounts`
8. **版本管理与发布** → 创建版本 → 发布（可用范围选自己即可免审），在飞书里搜索你的应用名开用！

> **说明**：所有交互卡片（列表、追问、归档、战绩、授权面板）全部由代码动态生成，**不需要**在飞书卡片搭建工具里手动配置任何卡片样式。

</details>

<details>
<summary><b>Telegram 机器人配置指南（3 分钟）</b></summary>

1. 在 Telegram 找 **@BotFather**，发 `/newbot` 按提示创建机器人
2. 将拿到的 token 填入 `.env` 的 `TELEGRAM_BOT_TOKEN`（国内网络需填 `TELEGRAM_PROXY`）
3. 可选：给 BotFather 发 `/setcommands`：
   ```
   list - 还在倒计时的收藏
   stats - 我的收藏战绩
   help - 使用说明
   ```

</details>

---

## 项目结构

```text
app/
├── config.py              # 所有可调参数（节奏、分类、分页、LLM）
├── linkparse.py           # 抖音 / 小红书 / B站 / 公众号分享文案解析
├── douyin.py              # 抖音官方 CLI 封装（收藏夹同步 + 飞书内扫码登录）
├── bilibili.py            # B 站纯 API 集成（扫码登录 + 收藏/稍后再看同步 + AI 字幕）
├── xhs.py                 # 小红书按需同步（零轮询防风控）
├── llm.py                 # OpenAI 兼容 LLM 压缩器（默认 DeepSeek）
├── store.py               # SQLite 存储、状态机、行为埋点
├── service.py             # 渠道无关的核心交互逻辑
├── messages.py            # 产品人格（所有对用户说的话）
└── channels/
    ├── feishu_bot.py      # 飞书长连接、连接池复用、异步事件处理
    ├── feishu_cards.py    # 飞书交互卡片（收藏 / 分类 / 归档 / 战绩）
    └── telegram_bot.py    # Telegram 长轮询适配器
deploy/                    # systemd 常驻服务与一键更新脚本
tests/                     # 时间快进生命周期单元测试
```

运行单元测试：

```bash
uv run python -m unittest -v
```

---

## Roadmap

- [x] 飞书 + Telegram 双渠道核心过期循环
- [x] 飞书交互卡片与底部自定义菜单（收藏 / 分类 / 归档 / 战绩）
- [x] Docker Compose 一键自托管
- [x] 接入抖音官方 CLI：每分钟自动增量同步抖音原生收藏夹
- [x] 接入 B 站：收藏夹 & 稍后再看自动同步 + 真实 AI 字幕 + DeepSeek 30 秒精华版
- [ ] 抖音视频理解（30 秒精华版）：接入第三方音频解析 + 云端 ASR（接口已预留）
- [ ] 接入小红书收藏夹低频同步
- [ ] 每周复盘报告：“这周你收了 12 条，真正看完 2 条”
- [ ] 支持在对话里自定义分类标签

---

## License

[MIT](LICENSE)
