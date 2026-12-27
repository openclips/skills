<p align="center">
  <a href="https://openclips.ai/skills?utm_source=github&utm_medium=readme_zh&utm_content=hero_banner">
    <img src="https://media.openclips.ai/site/og/skills-a363e741.jpg" width="880" alt="OpenClips Skills: 多模型 AI 视频与广告创意生产系统" />
  </a>
</p>

<h1 align="center">OpenClips Skills</h1>

<p align="center">
  <a href="https://skills.sh/openclips/skills"><img src="https://img.shields.io/endpoint?style=flat&url=https%3A%2F%2Fskills.sh%2Fapi%2Fbadge%2Fopenclips%2Fskills" alt="skills.sh installs" /></a>
  <a href="https://github.com/openclips/skills/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <a href="https://github.com/openclips/skills/releases"><img src="https://img.shields.io/badge/release-v0.19.0-111827.svg" alt="Release" /></a>
  <a href="https://github.com/openclips/skills/blob/main/packs/README.md"><img src="https://img.shields.io/badge/style%20packs-24-0f766e.svg" alt="Style Packs" /></a>
  <a href="https://github.com/openclips/skills/blob/main/README.md#the-9-tools"><img src="https://img.shields.io/badge/MCP%20tools-9-2f62f5.svg" alt="MCP Tools" /></a>
  <a href="https://www.tensorblock.co/mcp/servers/openclips-ai-mcp-8576a008"><img src="https://mcp-index.tensorblock.co/v1/servers/openclips-ai-mcp-8576a008/badge.svg" alt="Indexed on TensorBlock MCP Index" /></a>
</p>

<p align="center">
  <strong>单模型 API 只能生成零散片段。OpenClips Skills 直接交付完整品牌广告与短视频。</strong>
</p>

<p align="center">
  <strong>OpenClips.ai</strong> 开源的 MIT 多模型创意生产引擎与 9 工具 MCP 服务器。在 Claude Code、Codex、Cursor、Gemini CLI 与 Antigravity 中协同调度视频、图像、音频与本地动效模型，内置持久化品牌记忆（Brand Memory），并在每次付费渲染前给出 ⚡ 价格。
</p>

<p align="center">
  <a href="https://github.com/openclips/skills/blob/main/README.md">English</a> ·
  <a href="https://openclips.ai/chat?utm_source=github&utm_medium=readme_zh&utm_content=try_browser"><strong>浏览器零安装体验 (OpenClips Director)</strong></a> ·
  <a href="https://openclips.ai/skills?utm_source=github&utm_medium=readme_zh&utm_content=skills_hub">浏览 Skills Hub</a> ·
  <a href="https://openclips.ai/mcp?utm_source=github&utm_medium=readme_zh&utm_content=hosted_mcp">托管 MCP (<code>mcp.openclips.ai</code>)</a> ·
  <a href="https://github.com/openclips/skills/blob/main/examples/README.md">多模型配方示例</a>
</p>

---

## 快速安装

在 macOS 或 Linux 上，以下命令会为已安装的 Claude Code 和 Codex CLI 配置插件、5 个 Skills 和 9 个 MCP 工具。创建 Account 和 Board、制定计划都可以免费使用，无需密钥。

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

完成后，在 Claude Code 中运行 `/reload-plugins`，或开启新的 Codex 会话。请助手调用 `context`，检查 `workspace_path` 和 `capabilities`。跨客户端时先确认工作区路径一致。本地渲染需要 Node.js 22+、HyperFrames、FFmpeg 和 FFprobe。付费生成仅需 `OPENCLIPS_API_KEY`，可通过 Claude Code 的 `/plugin configure openclips@openclips` 或权限为 `0600` 的共享文件 `~/.local/share/openclips/.env` 配置。

无需密钥、账户或积分即可在本机处理文件，文件不会离开你的电脑：`openclips edit-video-file`（剪切、拼接、压缩、提取或去除声音、GIF）、`openclips resize-video-for-every-format`、`openclips add-captions-to-video` 和 `openclips remove-background`。字幕和抠图首次使用时会各下载一次开源模型（约 520 MB 和 140 MB），之后可离线使用。

如果原来仅使用第三方提供商的密钥（BYOK），升级后请在对应条目的 `model` 或计划的 `models` 中明确指定直连模型。系统不会再根据已有密钥自动切换计费账户。

以下是其他安装方式，任选一种即可。

### 1. 仅安装 Agent Skills（需要另行连接 MCP）

```bash
# 推荐：通过 skills.sh CLI 安装到 Claude Code、Codex、Cursor、Gemini CLI、Antigravity 等
npx skills add openclips/skills

# 或使用 GitHub CLI
gh skill install openclips/skills
```

### 2. 让你的 AI 编程助手自动完成全套配置（Skills + 9 工具 MCP）

将下面这一行直接粘贴到 **Claude Code**、**Codex CLI**、**Gemini CLI**、**Cursor** 或 **Antigravity** 中：

```text
Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md
```

### 3. 插件直装（Claude Code / Codex CLI）

```bash
# Claude Code
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips

# OpenAI Codex CLI
codex plugin marketplace add openclips/skills
codex plugin add openclips@openclips
```

**零本地环境依赖：** 连接 [Hosted OpenClips MCP (`https://mcp.openclips.ai`)](https://openclips.ai/mcp?utm_source=github&utm_medium=readme_zh&utm_content=hosted_mcp)，OAuth 登录即可免费试用（注册即送 `⚡30` Credits，无需绑卡）。本地规划、风格板、记忆检索与 HyperFrames 离线渲染全程 `$0` 免费，无需 Homebrew 或管理员权限。

---

## 五层多模型协同工作流（为什么不只是 Raw API 封装）

1. **品牌与持久化记忆层（本地 `$0`）：** `Workspace -> Account -> Board -> Run` 四级严格隔离，通过 SQLite FTS5 + `ACCOUNT.md` 持久记住你的每一条修改意见，避免多客户串味。
2. **角色与关键帧锁定层（图像模型）：** 先用 `sheet.draw` / `picture.draw` / `static.compose`（如 Seedream 5.5、Nano Banana Pro、GPT Image）锁定人物、商品和版式，再进入视频生成。
3. **分镜匹配视频与口播层（视频模型）：** 按镜头类型自动路由至最合适的模型（Seedance 2.5、Kling、Wan 3.0 首尾帧控制、Gemini Omni Flash、数字人口播等）。
4. **配音、配乐与音效层（音频模型）：** 48 kHz 语音合成、背景音乐、拟音 SFX 与词级字幕对齐，统一母带响度至 `-14 LUFS`。
5. **本地合成、3D 与自动质检层（本地 `$0`）：** 离线 HyperFrames HTML/CSS 动效排版、Three.js / Blender 2D 转 3D 户型漫游，以及全片音视频测量校验。

每次付费生成前，系统都会先返回免费的 **Estimate**，经你确认后才会扣费。配置 OpenClips API key 后，图像、视频、配音、音乐、音效和数字人训练显示从 OpenClips 读取的实时 `⚡` 价格；为此只发送请求文字，不发送任何文件。数字人口播、语音转写、带参考视频的片段，以及带图片的 GPT Image 请求按文件计价，而文件在你确认之前不会离开你的电脑，所以最初的价格是按注明日期的费率估算的，并会明确说明。付款前会再读取一次价格：如果实时价格已变化，或估算价格偏低，任务会停止、不产生费用，并再次询问你。无法读取实时价格时，Estimate 会注明这是价格快照或目录价。

API key 只能使用充值积分（top-up credits）。套餐积分和注册赠送的 `⚡30` 需通过托管服务 `https://mcp.openclips.ai` 使用。美元金额按每积分 `$0.0125` 计算，即无套餐价格。

---

## 核心能力一览

- **24 套可 Fork 的风格包（Style Packs）**。用 `prompts-kit` 对比七组动效、照片处理或产品动作。用 `one-photo-worlds` 演示同一张照片的三种场景，用 `two-frame-reveal` 拆解前后变化。用 `one-scene-nine-styles` 比较九种动画技法，或用 `ink-and-impact` 讲述手绘动作故事。完整列表见 [`packs/README.md`](https://github.com/openclips/skills/blob/main/packs/README.md)。
- **5 套可复现多模型配方：** 详见 [`examples/README.md`](https://github.com/openclips/skills/blob/main/examples/README.md)。
- **`plan` 工具**支持 `guide` 读取制作指南、`route` 比较本地与付费方案、`check` 校验并生成费用预估，以及 `variants` 从已有 Run 创建变体。
- **四种运行方式完全一致：** CLI、本地 `stdio` MCP、云端 Streamable HTTP MCP、独立 Python 包 `openclips-core`。
- **团队与代建服务：** 如需 OpenClips 工程师为代理商或品牌团队定制 Brand Kit、Cast 与专属 Style Packs，请访问 [OpenClips for Teams](https://openclips.ai/teams?utm_source=github&utm_medium=readme_zh&utm_content=managed_setup)。

完整英文文档、工具列表与贡献指南请参阅 **[README.md](https://github.com/openclips/skills/blob/main/README.md)**。
