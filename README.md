# 会过期的收藏夹 · v0.1

> 一个会追着你问"这条你到底还看不看"的收藏 agent：收藏 7 天就会过期，拖得越久越难再拖，直到你真正看完。

## 核心循环

```
分享链接给机器人 ──> 收下，倒计时 7 天
                         │
                      到期追问 ──✅ 看完了 ──> 归档
                         │     ──🗑 不要了 ──> 扔掉
                         │     ──（24h 不理）──> 💨 过期销毁
                         │
                      📌 留下（按钮延迟出现）──> 再倒计时 7 天
```

留下越来越难：

| 第几次追问 | 「留下」按钮 | 额外门槛 |
|---|---|---|
| 1 | 5 秒后出现 | — |
| 2 | 30 秒后出现 | 文案升级 |
| 3 | 30 秒后出现 | 必须写一句理由 |
| 4+ | 30 秒后出现 | 引用你上次的理由来"质问"你 |

节奏全部在 `.env` 里可调，文案全部在 [app/messages.py](app/messages.py)。

## 跑起来

```bash
cp .env.example .env   # 已经帮你复制好了，填凭证即可
uv run python main.py telegram   # 跑 Telegram 版
uv run python main.py feishu     # 跑飞书版（另开一个终端）
uv run python -m unittest -v     # 跑测试
```

两个版本可以同时跑，共用 `data/saves.db`。

**自测建议**：把 `.env` 里 `EXPIRE_SECONDS=60`、`GRACE_SECONDS=120`、`TICK_SECONDS=5`，一分钟就能走完一轮。

## 申请 Telegram 机器人（3 分钟）

1. Telegram 里找 **@BotFather**，发 `/newbot`，按提示起名
2. 拿到 token，填进 `.env` 的 `TELEGRAM_BOT_TOKEN`
3. 国内网络：把代理地址填进 `TELEGRAM_PROXY`（如 Clash 的 `http://127.0.0.1:7890`）
4. 可选：给 BotFather 发 `/setcommands`，填入：
   ```
   list - 还在倒计时的收藏
   stats - 我的收藏战绩
   help - 怎么用
   ```

## 申请飞书机器人（10 分钟）

1. 打开 [飞书开放平台](https://open.feishu.cn/app) → **创建企业自建应用**
2. **添加应用能力** → 机器人
3. **权限管理** → 开通：
   - `im:message`（获取与发送单聊、群组消息）
   - `im:message.p2p_msg:readonly`（读取用户发给机器人的单聊消息）
   - `im:message:send_as_bot`（以应用身份发消息）
4. **凭证与基础信息** → 复制 App ID / App Secret 到 `.env`
5. **先在本地启动** `uv run python main.py feishu`（长连接要求程序在线才能保存配置）
6. **事件与回调**：
   - 事件配置 → 订阅方式选 **使用长连接接收事件** → 添加事件 `接收消息 im.message.receive_v1`
   - 回调配置 → 订阅方式选 **使用长连接接收回调** → 添加 `卡片回传交互 card.action.trigger`
7. **版本管理与发布** → 创建版本 → 发布
8. 飞书里搜索你的应用名，打开对话即可

## 在 iPhone 上怎么收藏

- 抖音 / 小红书：**分享 → 复制链接**，粘贴发给机器人
- 或者 **分享 → 更多 → Telegram / 飞书** → 选机器人

## 结构

```
app/
  config.py        所有可调参数
  linkparse.py     从分享文案里抠链接和标题
  store.py         SQLite + 状态机 + 埋点
  service.py       渠道无关的交互逻辑
  messages.py      产品人格（所有文案）
  channels/
    telegram_bot.py
    feishu_bot.py
tests/test_flow.py 快进时间跑完整生命周期
```

## 下一步可能做的

- [ ] agent 读懂视频内容（字幕 / 正文）→ 第 4 次追问时直接给 3 分钟精华版
- [ ] "看几秒"的真实校验（经由跳转链接记录打开时间）
- [ ] 每周复盘："这周你收了 12 条，真正看完 2 条"
