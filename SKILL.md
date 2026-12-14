---
name: wechat-export
description: 导出 Mac 微信群聊/私聊记录为格式化 markdown（含图片解密、语音转文字），可放入 Obsidian 或任意文件夹；每周例行导出有一条命令（导出、体检、归档、打 zip、出报告）。当用户要求导出微信聊天记录、归档微信群聊、"导出本周/上周的群记录"、"看看缺哪段语音"，或提到"微信导出""wechat export"时触发。仅支持 macOS + Mac 微信 4.0+。
arguments: [chat_name]
argument-hint: [群聊或联系人名称]
allowed-tools: Bash Read Write Edit Glob Grep
metadata:
  short-description: 导出微信聊天到 markdown
---

# wechat-export

把 Mac 微信的群聊/私聊记录导出成排版好的 markdown，图片自动解密还原。全程读本地数据库，微信不用在线。

> `<skill_dir>` = 本 skill 所在目录。Claude Code 下通常 `~/.claude/skills/wechat-export`，Codex 下 `~/.codex/skills/wechat-export`。下面命令里把它替换成实际路径（或先 `cd` 进去）。

## 第 0 步：环境体检（首次使用必做）

先跑体检，它会逐项检查并告诉你缺什么、怎么补：

```bash
python3 <skill_dir>/scripts/doctor.py          # 只检查
python3 <skill_dir>/scripts/doctor.py --fix    # 检查 + 自动装能自动装的（pip/npm/密钥）
```

体检通过再往下走。它把「能自动装的」和「只能你手动做的」分开了：

- **能自动装**（加 `--fix`）：pycryptodome、libzstd（`brew install zstd`，多分片消息解压用）、wechat-cli（需已装 Node）、ffmpeg（需已装 Homebrew）、`wechat-cli init` 提取密钥
- **只能手动做**：
  1. 给终端授权 **完全磁盘访问权限**：系统设置 → 隐私与安全性 → 完全磁盘访问权限 → 打开你用的终端（Terminal / iTerm / VS Code），然后**完全退出终端再重开**
  2. 装并**登录一次 Mac 微信**（4.0+）
  3. 没装 Node 的先去 https://nodejs.org 装；没装 Homebrew 且要导图片的去 https://brew.sh 装

## 第 1 步：一键导出（推荐）

体检通过后，一条命令跑完全程（导出 → 图片解密 → 格式化）：

```bash
python3 <skill_dir>/scripts/wechat_export.py "群聊或联系人名称"
```

常用参数：

```bash
# 指定时间范围
python3 <skill_dir>/scripts/wechat_export.py "AI交流群" --since 2026-01-01 --until 2026-03-31
# 全部历史
python3 <skill_dir>/scripts/wechat_export.py "AI交流群" --all
# 指定输出目录
python3 <skill_dir>/scripts/wechat_export.py "AI交流群" --out ~/Desktop/导出
```

不加 `--since` 默认最近 90 天。

消息时间和日期分界跟**系统时区**走。电脑时区不是北京时间（比如人在海外）就在命令前加 `TZ=Asia/Shanghai`，否则每条时间会偏移、跨零点的消息会串到相邻一天：

```bash
TZ=Asia/Shanghai python3 <skill_dir>/scripts/wechat_export.py "AI交流群" --since 2026-10-20 --until 2026-10-26
```

**聊天名称必须和微信里显示的完全一致**，不确定就先 `wechat-cli sessions --limit 30` 或 `wechat-cli contacts --query "关键词"` 查。

### 输出去哪

编排脚本自动决定输出目录，优先级：

1. `--out` 指定的
2. 环境变量 `WECHAT_EXPORT_DIR`
3. 检测到的 Obsidian vault 下的 `微信记录/`（iCloud 路径，若存在）
4. 兜底 `~/Desktop/微信导出/`

成品是 `<输出目录>/{聊天名}.md`，图片在同级 `img/`。

### 语音转文字（自动）

微信语音导不出原音（原音在 `media_N.db`，新分片通常没有密钥），但**在 Mac 微信里点过「转文字」的语音，转写结果就存在消息库里**，导出时会自动带上：

```
**张三** `09:00`
[语音 51s·微信转文字]
今天想跟大家分享两个点，第一个是……
```

- 没点过「转文字」的语音只有 `[语音 51s]` 占位。想补：在 Mac 微信里把那几条点一下转文字，重新导出即可，不用截图或复制粘贴。
- 文字与微信界面显示的一致，不做修正。秒数按毫秒时长截断，比微信界面显示的四舍五入值可能少 1 秒。
- 技术位置：语音行（local_type=34）的 `packed_info_data`，protobuf 字段 5 → 子字段 2；时长在 `message_content` 的 `voicelength`（毫秒）。实现见 `shard_reader.py` 的 `voice_transcript()`。

**人工整理回填（兜底）**：库里没有转写的语音（比如只在手机上转过、或想放原音转写稿），可以把文字整理成 markdown 放到 `<输出目录>/语音整理/YYYY-MM-DD 发送人 长语音.md`（页首 `date:` / `speaker:` 两行，正文每段 `## 语音 N：标题` + `**语音信息**：HH:MM:SS · 秒数`），一键导出完成后会自动注回还空着的占位处。`语音整理/` 没有任何脚本会写，导出产物随便重导都不会丢。

- 不想回填：加 `--no-voice-backfill`
- 单独跑：`python3 <skill_dir>/scripts/voice_backfill.py <输出目录>`（幂等，可重复；已带文字的语音会跳过）
- 匹配规则：日期 + 发送人 + HH:MM（日期取文件里的 `## YYYY-MM-DD` 分节，只动整理页 date 那一天）；同一分钟多条按顺序消费

## 每周导出（一条命令，例行用这个）

每周把一个群导出来、归档、打包发人，用 `weekly_export.py`。它把「算周范围 → 导出 → 体检 → 写归档 → 打 zip → 校验 → 出报告」全做完，**不要自己拼这些步骤，也不要手工改成品**。

```bash
python3 <skill_dir>/scripts/weekly_export.py "群名" --archive <归档目录> --week this
```

| 参数 | 说明 |
| --- | --- |
| `--week` | `this` 本周（默认，导到当前为止）/ `last` 上周（完整一周）/ `2026-12-09` 那天所在的周 |
| `--archive` | 归档目录，必须已存在。写入 `<周一>至<周日>.md`，图片进同级 `img/` |
| `--username` | 聊天 ID（`xxx@chatroom`）。群名会变的群用它定位，更稳 |
| `--zip-prefix` | zip 文件名前缀，默认用群名。成品 `<前缀>_<YYYYMMDD>-<YYYYMMDD>.zip` |
| `--zip-dir` | zip 放哪，默认桌面。`--no-zip` 只写归档 |
| `--tz` | 默认 `Asia/Shanghai`，脚本自己设时区，不用再加 `TZ=` |

**跑完怎么回话**：报告最后的「需要你处理」一段就是要转告用户的全部内容，照实转述，再附上报告里打印的周文件和 zip 两个路径。报告里的数字（消息数、语音数、图片数）直接引用，不要自己再数。

**三种结果**：

1. 「没有需要补的」→ 完成，汇报即可。
2. 列出若干条语音缺文字，或若干张图只有缩略图 → 把清单（日期、时间、发送人）原样给用户，请他在 Mac 微信里点「转文字」/ 点开图片。用户说点好了，**重跑同一条命令**，脚本会自己对比、只补新增的部分。重跑后还缺就再报一次，不要猜测原因。
3. 退出码 2，「有 N 行会被改掉，没有覆盖」→ 归档里那一周的旧文件含有重导会丢的内容。**不要加 `--force`**，把列出的行转告用户，由用户决定。

**不要做的事**：不要跑 `wechat-cli init`；不要手工编辑周文件去补语音文字（文字只能来自微信库或 `语音整理/`）；不要删除或改名归档目录；周日当天导的是「到当前为止」，用户之后要完整版就用 `--week last` 重跑。

**只有占位的内容**（视频、视频号、文件、合并转发里的附件）报告里会单列，脚本不导这些，照实告诉用户即可；用户点名要某个文件再单独处理。

## 第 2 步（可选）：分步执行

一键脚本内部就是下面几步，需要单独调试某一步时用：

```bash
# a. 拿 username（取 JSON 里的 username 字段，如 123@chatroom）
wechat-cli history "群名" --limit 1
# b. 导出原始 markdown —— 走多分片读取器（见下方说明）
python3 <skill_dir>/scripts/shard_reader.py "群名" --username "123@chatroom" \
    --start-time 2026-01-01 --limit 20000 --output /tmp/raw.md
# c. 图片解密
python3 <skill_dir>/scripts/export_images.py --input /tmp/raw.md --username "123@chatroom" --output /tmp/withimg.md
# d. 格式化
python3 <skill_dir>/scripts/format_chat.py --input /tmp/withimg.md --output ~/out/群名.md --title "群名"
```

> **为什么第 b 步不用 `wechat-cli export`**：微信 4.0 会把消息轮换存进多个加密分片
> （`message_0.db` / `message_1.db` / `message_2.db` …），wechat-cli 0.2.4 只读第一个分片，
> 一旦发生轮换就读不到新分片里的近期消息（表现为"只导出到某个日期之前"）。`shard_reader.py`
> 用纯 Python 解密并合并全部分片（zstd 走 ctypes 绑定系统 libzstd，需 `brew install zstd`），
> 输出与 wechat-cli 完全一致的 markdown。username 解析仍用 wechat-cli（老群/私聊在旧分片里也在）；
> 仅当某聊天**只**存在于新分片（轮换后才首次出现）时 wechat-cli 解析不出 username，需手动指定。

格式化规则：按日期分节、`**发送者** 时间`、图片独占一行、引用回复用 `> _被引用者: 原文_`、清理拍了拍/红包/XML 残片、位置和联系人卡片转为可读文字、语音视频保留时长，语音带微信已转好的文字，合并转发的聊天记录逐条展开为引用行（`> **发送人** 时间：内容`，其中的图片/视频只留类型占位）。

## 常见报错对照

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 读不到微信目录 / PermissionError | 终端没有完全磁盘访问权限 | 授权后**完全退出终端重开** |
| 找不到 wxid 账号 | 微信没登录过 | 打开并登录一次 Mac 微信 |
| 密钥文件不存在 | 没跑 init | `wechat-cli init` 或 `doctor.py --fix` |
| 图片全部「无文件」 | username 传错 | 用 `history --limit 1` 重新确认 |
| wxgf 图片解密失败 | 缺 ffmpeg | `brew install ffmpeg`（只影响这类图） |
| 只导出到某个日期之前 / 近期消息缺失 | 微信轮换出新分片，旧路径读不到 | 已由 `shard_reader.py` 修复；确认 `doctor.py` 里 libzstd 为 ✓ |
| 压缩消息（图片/引用/长文本）丢失 | 缺 libzstd | `brew install zstd` |
| 查不到聊天 | 名称对不上 | `wechat-cli sessions` / `contacts` 查准确名字 |
| 时间差了几小时 / 消息跑到相邻一天 | 系统时区不是北京时间 | 命令前加 `TZ=Asia/Shanghai` |
| 体检提示某个 `message_N.db` 没有密钥 | init 之后微信又轮换出了新分片 | 只在确认缺内容时跑 `wechat-cli init --force`（会给微信重签名） |

## 技术参考（排障用）

图片映射链（不要用 hardlink.db 的 _rowid_）：

```
message_*.db → Msg_{md5(username)} 表 → local_type=3 的行
  → 用 local_id + create_time 区分轮换库中的重复编号
  → packed_info_data (protobuf blob) 扫 32 字节 hex → 文件 MD5
  → attach/{md5(username)}/{YYYY-MM}/Img/{md5}[_h|_t].dat
  → V2 解密 (AES-128-ECB + XOR)
```

- **数据库解密**：message_*.db 是 SQLCipher 4 自定义参数，不能用 sqlcipher CLI 直接开，脚本用 Python 逐页解密（AES-256-CBC / HMAC-SHA512 / reserve=80 / page=4096）。密钥在 `~/.wechat-cli/all_keys.json`。
- **数据库轮换**：微信会新增 `message_N.db`，而且 `local_id` 会重新从小号开始。脚本扫描全部数字编号库，只接受同一分钟内的唯一候选；图片按内容 MD5 命名，避免跨库或跨聊天覆盖。
- **图片密钥**（与库密钥不同）：从 `app_data/net/kvcomm/key_<uin>_*.statistic` 推导，`aes_key = MD5(str(uin)+wxid)[:16]`，`xor_key = uin & 0xFF`。`export_images.py` 的 `find_image_keys()` 自动推导，无需手配。
- **wxgf**：微信 HEVC 容器，跳到 NAL start code `\x00\x00\x00\x01` 后用 ffmpeg 转 jpg。
- 多 wxid 目录时取 `~/.wechat-cli/config.json` 的 `db_dir` 对应那个。
- sqlcipher **不是**必需依赖（脚本纯 Python 解密），无需安装。
