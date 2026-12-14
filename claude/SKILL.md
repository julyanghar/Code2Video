---
name: code2video-claude
description: Code2Video 的 Claude 版——不用任何 API key，由 Claude Code 自己当 Planner、Coder、Critic，把一个知识点做成 Manim 教学视频；流程、版式和 prompt 沿用 showlab/Code2Video 原版（prompt 直接由原版 prompts/ 里的函数生成）。当用户说"做一个 XX 的教学视频/讲解动画"、"用 Code2Video 生成 XX 的视频"、"/code2video-claude XX"时使用。
---

# Code2Video Claude 版

原版 [agent.py](../src/agent.py) 的每一步都把 prompt 发给外部模型：Planner 和 Coder 用 LLM API，Critic 用 Gemini 看视频，图标用 IconFinder，所以要 API key。Claude 版保留原版的流程、版式和 prompt，只把"发给模型、等回答"换成你自己读 prompt、自己作答：

- 需要大模型的步骤（写大纲、分镜、每节代码，看画面挑布局问题）由你在会话里做；
- 其余步骤由本目录的 [c2v.py](c2v.py) 做：用原版 `prompts/` 里的函数打印 prompt（与原版逐字相同）、调用 manim 渲染、抽帧叠网格、用 ffmpeg 拼接。

全程不调用任何外部模型 API，也不需要 `src/api_config.json`。

## 准备

```bash
PY="$(dirname "$(readlink -f "$(command -v manim)")")/python"   # 装了 manim 的那个 Python
C2V="<本 skill 的 Base directory>/c2v.py"
```

第一次用先确认 `manim --version`、`ffmpeg -version`、`dvisvgm --version` 都能跑。公式（`MathTex`）需要 LaTeX 里有 `preview`、`babel-english` 两个宏包和 `dvisvgm` 程序；TinyTeX 用 `tlmgr install preview babel-english dvisvgm` 安装，再把 `dvisvgm` 放到 PATH 上。中文讲解需要系统里有中文字体（如 Noto Sans CJK SC）。

## 流程

一个主题一个目录，默认在仓库的 `src/CASES/claude/<idx>-<英文名>/`（`CASES/` 已被 .gitignore 忽略）。中间产物全部落盘；上下文被压缩后，先跑 `$PY $C2V status $CASE` 看做到哪一步，再接着做。

1. **大纲**：`$PY $C2V init "<主题>" [--name 英文名] [--duration 分钟] [--source 素材文档]`，打印 `CASE=...` 和原版大纲 prompt。按 prompt 作答，把 JSON 写到 `$CASE/outline.json`。主题不是英文时必须给 `--name`；`--duration` 默认 5，与原版相同。用户给了文章、笔记等素材时加 `--source`（可重复，给多个文件）：init 和 storyboard 会在 prompt 后面打印素材路径和使用要求，素材路径记在 `meta.json` 里，`status` 也会显示。
2. **分镜**：`$PY $C2V storyboard $CASE`，把 JSON 写到 `$CASE/storyboard.json`。
3. **图标（可选；原版单主题脚本默认开启）**：`$PY $C2V assets $CASE` 打印挑关键词的 prompt。需要图标就运行 `$PY $C2V icons $CASE 词1 词2 …`（从 Iconify 下载，不要 key），它会打印放置图标的 prompt；按要求在第一节和最后一节的 animations 里加上 `[Asset: 路径]`，整份分镜另存为 `$CASE/storyboard_with_assets.json`。不需要图标就跳过这一步。
4. **每节代码**：`$PY $C2V code $CASE section_k` 打印这一节的代码 prompt；把代码写到 `$CASE/section_k.py`，再运行 `$PY $C2V render $CASE section_k`。报错按下面"修错"处理。也可以几节都写完后用 `$PY $C2V render $CASE all` 并行渲染。
5. **Critic（每节最多 2 轮，与原版 `feedback_rounds=2` 相同）**：`$PY $C2V critic $CASE section_k --round r` 打印原版布局检查 prompt 和几张抽帧拼图的路径。用 Read 逐张看拼图，按 prompt 规定的 JSON 格式把反馈写到 `$CASE/critic/section_k_r<r>.json`。`has_issues` 为 false 就结束这一节的 Critic；否则按下面"按 Critic 反馈改"处理，改完进入下一轮。第 2 轮的反馈改完后只需确认能渲染成功，不再开第 3 轮（与原版相同）。
6. **成片**：`$PY $C2V merge $CASE` 按分镜顺序拼成 `$CASE/<英文名>.mp4`（480p15，与原版相同）。要高清版就先 `$PY $C2V render $CASE all --quality h`，再 `$PY $C2V merge $CASE --quality h`。
7. **汇报**：先从成片里每节各取一帧（`ffmpeg -ss <秒> -i 成片 -frames:v 1 x.png`）用 Read 看一眼，确认各节顺序对、没有坏帧。然后汇报：成片路径和总时长；每节是否渲染成功；Critic 每轮发现了什么、改掉了什么；跳过了哪些节、为什么。

## 作答规则

打印出的 prompt 就是原版发给模型的原文，照它的要求和输出格式作答。此外守下面几条 Claude 版的约定：

- **素材**：有素材文档时先用 Read 读完。事实和数字只取自素材；素材里标为推算或推断的，视频里也要标出来；素材没有的不要补。素材里和讲解无关的部分（如项目内部讨论）可以不放，汇报时写明略了哪些。
- **语言**：标题和讲解行用用户的语言。写中文时每行不超过 20 个汉字（对应原 prompt "每行不超过 10 个词"）。JSON 键名、section id、变量名保持英文。
- **基类**：节文件开头两行固定为 `from manim import *` 和 `from teaching_scene import TeachingScene`，不要在节文件里再定义 TeachingScene。原版是生成代码后再用 `replace_base_class` 换回标准基类，效果相同。`teaching_scene.py` 由 c2v.py 在每次渲染前按 [base_class.py](../prompts/base_class.py) 重写，不要改它。
- **定位**：整体摆放只用 `place_at_grid` / `place_in_area`（原 prompt 的要求）。依附在某个对象上的东西可以相对它定位：标签用 `next_to`，坐标平面里的向量用 `plane.c2p` 求端点。
- **排版**：右侧网格是 6×6 个边长 1 单位的格子，x 从 0 到 6，y 从 2.7 到 −3.3；讲解行在 x < 0 的左侧。同一节里先后出现的元素要么互不重叠，要么前一个先 `FadeOut`。对网格（`NumberPlane`）做矩阵变换前，先算变换后的范围：矩阵会把网格拉大，很容易伸出右侧区域、压到讲解行或标题。放不下时用一张静止的背景网格，只变换一小片由 `Line` 组成的格子。
- **讲解行**：只改颜色，颜色与对应的动画元素一致；标题和讲解行的大小、位置不动。
- 不要改 `prompts/`、`src/` 里的原版代码，不要调用任何外部模型 API。

## 修错（对应原版 ScopeRefine）

- render 失败时会打印 traceback 的最后 60 行和完整日志路径。先只改报错的那几行；同一节修到第 5 次还不行，就用 `$PY $C2V code $CASE section_k --attempt 2`（带上原版"改用简单、稳妥的写法"的提示）重写这一节。重写 3 次仍失败就放弃这一节，成片时用 `merge --skip-missing` 跳过，并在汇报里写明。原版也是跳过失败的节，只是它的上限更高（每次生成最多修 10 次、最多重新生成 10 次）。
- 原 prompt 写的是 Manim Community v0.19.0；如果装的版本不同，API 拿不准时去读已安装版本的源码，不要凭印象写。

## 按 Critic 反馈改（对应原版 optimize_with_feedback）

1. 先把当前代码备份为 `$CASE/critic/section_k_r<r>_before.py`。写反馈时 solution 里的行号要对着当前代码核对：critic 打印的位置表只给出 `place_at_grid` / `place_in_area` 那几行的行号，别的行先 `grep -n` 查。
2. 按每条 improvement 的 solution 改代码。原版只自动替换 solution 里写明行号的那一行 `place_at_grid` / `place_in_area`（GridCodeModifier），其余建议会被丢掉；Claude 版把其余建议也落实，比如该 `FadeOut` 的元素没有 `FadeOut`、标签离对象太远。
3. 重新 render。失败就修，最多 3 次（与原版 `max_mllm_fix_bugs_tries=3` 相同）；还不行就把备份拷回去、重新 render，这一节保留改之前的版本。

## 和原版的差别

- Critic 看的是抽帧拼图（默认每秒一帧，去掉静止重复的帧，叠了 A1–F6 网格），不是整段视频；两帧之间一闪而过的问题可能漏掉，需要时用 `--every 0.5` 加密。
- 图标只走 Iconify（原版里 IconFinder 失败时的退路），不需要 key。
- 参考图：映射表 `json_files/long_video_ref_mapping.json` 的键是下划线形式，原版用带空格的原始主题名去查，117 个主题一个参考图都查不到；Claude 版两种写法都查，能给 30 个主题找到参考图。查到了就用 Read 真的去看（原版的文本 API 并不发送图片）。
- 每轮 Critic 的反馈 JSON 都存盘，原版只留在内存里。
- 不含论文的评测部分：`src/eval_TQ.py`、`src/eval_AES.py` 仍需要 VLM API。

## 安装

把本目录软链进 Claude Code 的 skills 目录：

```bash
ln -s <仓库路径>/claude ~/.claude/skills/code2video-claude
```
