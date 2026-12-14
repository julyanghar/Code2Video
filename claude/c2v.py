#!/usr/bin/env python3
"""Code2Video Claude 版的辅助脚本。

原版 src/agent.py 把每一步的 prompt 发给外部模型 API；Claude 版由 Claude Code 自己读 prompt、自己作答。
本脚本只做不需要大模型的部分：用原版 prompts/ 里的函数拼出 prompt、渲染、抽帧叠网格、拼接成片。
用装了 manim 的那个 Python 运行（要用到 Pillow 和 requests，manim 环境里都有）。
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "src"))

from prompts import (  # noqa: E402
    base_class,
    get_prompt1_outline,
    get_prompt2_storyboard,
    get_prompt3_code,
    get_prompt4_layout_feedback,
    get_prompt_download_assets,
    get_regenerate_note,
)
from scope_refine import GridPositionExtractor  # noqa: E402

DEFAULT_CASES = REPO / "src" / "CASES" / "claude"
QUALITY_DIR = {"l": "480p15", "m": "720p30", "h": "1080p60", "p": "1440p60", "k": "2160p60"}
RENDER_TIMEOUT = {"l": 600, "m": 1800, "h": 3600, "p": 7200, "k": 7200}
FRAME_W, FRAME_H = 8 * 16 / 9, 8.0  # manim 默认画面的宽高（单位），用来把网格坐标换成像素
ROWS, COLS = "ABCDEF", "123456"


def topic_to_safe_name(topic):
    # 与 src/utils.py 的同名函数相同；没有直接 import，是因为 utils.py 顶部依赖 psutil，manim 环境里不一定装了
    safe = re.sub(r"[^A-Za-z0-9 _\-\{\}\[\]\+&=π]", "", topic)
    return re.sub(r"\s+", "_", safe.strip())


def scene_name(section_id):
    return f"{section_id.title().replace('_', '')}Scene"


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def reference_image(meta):
    mapping = load_json(REPO / "json_files" / "long_video_ref_mapping.json")
    # 表里的键是 safe name；原版 agent.py 用原始主题名查，带空格的主题查不到。这里两种都查
    name = mapping.get(meta["topic"]) or mapping.get(meta["safe_name"])
    return REPO / "assets" / "reference" / name if name else None


def source_note(sources):
    files = "\n".join(f"  {s}" for s in sources)
    return (
        f"\n素材文档（先用 Read 读完再作答）：\n{files}\n"
        "大纲、分镜和讲解行按素材的内容和结构来写：事实和数字只取自素材；"
        "素材里标为推算或推断的，视频里也要标出来；素材没有的不要补。"
    )


def storyboard_sections(case):
    path = case / "storyboard_with_assets.json"
    if not path.exists():
        path = case / "storyboard.json"
    return load_json(path)["sections"]


def load_section(case, section_id):
    for s in storyboard_sections(case):
        if s["id"] == section_id:
            return SimpleNamespace(
                id=s["id"], title=s["title"], lecture_lines=s.get("lecture_lines", []), animations=s["animations"]
            )
    sys.exit(f"分镜里没有 {section_id}")


def write_teaching_scene(case):
    # 原版生成代码后用 replace_base_class 强制换回标准基类；这里让每节 import 同一份标准基类，效果相同
    (case / "teaching_scene.py").write_text("from manim import *\n" + base_class, encoding="utf-8")


def code_sha(case, section_id):
    return hashlib.sha256((case / f"{section_id}.py").read_bytes()).hexdigest()


def ok_record(case, section_id, quality):
    return case / "logs" / f"{section_id}_{quality}.ok.json"


def current_video(case, section_id, quality):
    """这一节当前代码渲染出的视频；代码在渲染后又改过、或从没渲染成功，返回 None。"""
    record = ok_record(case, section_id, quality)
    if not record.exists() or not (case / f"{section_id}.py").exists():
        return None
    ok = load_json(record)
    if ok["sha256"] != code_sha(case, section_id) or not Path(ok["video"]).exists():
        return None
    return Path(ok["video"])


def duration(video):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout
    return float(out.strip())


def cmd_init(a):
    safe = a.name or topic_to_safe_name(a.topic)
    if not safe:
        sys.exit("主题里没有能当文件名的英文字符，请用 --name 给一个英文名，比如 --name Pythagorean_theorem")
    sources = [str(Path(s).resolve()) for s in a.source or []]
    missing = [s for s in sources if not Path(s).is_file()]
    if missing:
        sys.exit(f"素材文档不存在：{missing}")
    case = Path(a.cases).resolve() / f"{a.idx}-{safe}"
    case.mkdir(parents=True, exist_ok=True)
    meta = {"topic": a.topic, "safe_name": safe, "idx": a.idx, "duration_min": a.duration, "sources": sources}
    write_json(case / "meta.json", meta)
    write_teaching_scene(case)
    print(f"CASE={case}")
    ref = reference_image(meta)
    if ref:
        print(f"参考图：{ref}（下面的 prompt 说提供了参考图，先用 Read 看它）")
    print(get_prompt1_outline(knowledge_point=a.topic, duration=a.duration, reference_image_path=ref))
    if sources:
        print(source_note(sources))
    print(f"\n→ 按上面的要求作答，把 JSON 写到 {case / 'outline.json'}")


def cmd_status(a):
    case = Path(a.case).resolve()
    meta = load_json(case / "meta.json")
    print(f"主题：{meta['topic']}  目录：{case}")
    for s in meta.get("sources", []):
        print(f"素材文档：{s}")
    for name in ("outline.json", "storyboard.json", "storyboard_with_assets.json"):
        print(f"{name}: {'有' if (case / name).exists() else '无'}")
    if not (case / "storyboard.json").exists():
        return
    for s in storyboard_sections(case):
        sid = s["id"]
        has_code = (case / f"{sid}.py").exists()
        rendered = [QUALITY_DIR[q] for q in QUALITY_DIR if current_video(case, sid, q)]
        feedback = sorted(p.name for p in case.glob(f"critic/{sid}_r*.json"))
        print(f"{sid}: 代码 {'有' if has_code else '无'}；当前代码已渲染 {rendered or '无'}；Critic 反馈 {feedback or '无'}")
    for f in sorted(case.glob(f"{meta['safe_name']}*.mp4")):
        print(f"成片：{f}")


def cmd_storyboard(a):
    case = Path(a.case).resolve()
    outline = load_json(case / "outline.json")
    outline_text = json.dumps(
        {k: outline[k] for k in ("topic", "target_audience", "sections")}, ensure_ascii=False, indent=2
    )
    meta = load_json(case / "meta.json")
    print(get_prompt2_storyboard(outline=outline_text, reference_image_path=reference_image(meta)))
    if meta.get("sources"):
        print(source_note(meta["sources"]))
    print(f"\n→ 把 JSON 写到 {case / 'storyboard.json'}")


def cmd_assets(a):
    case = Path(a.case).resolve()
    sections = load_json(case / "storyboard.json")["sections"]
    picked = [sections[0], sections[-1]] if len(sections) > 1 else sections[:1]
    print(get_prompt_download_assets(storyboard_data={"sections": picked}))
    print(f"\n→ 有需要的关键词就运行 icons {case} 关键词1 关键词2 …（最多 4 个）；一个都不需要就跳过图标这一步")


def cmd_icons(a):
    from external_assets import SmartSVGDownloader

    case = Path(a.case).resolve()
    downloader = SmartSVGDownloader(str(case / "assets"))
    found = {}
    for keyword in a.keywords[:4]:
        # 原版先试 IconFinder（要 key），失败再走 Iconify；Claude 版不用 key，直接走 Iconify
        path = downloader._check_cache(keyword) or downloader._download_iconify(keyword)
        print(f"{keyword}: {path or '没找到'}")
        if path:
            found[keyword] = path
    print(downloader._build_enhancement_prompt(load_json(case / "storyboard.json"), found))
    print(
        f"\n→ 按上面的要求改第一节和最后一节的 animations，整份分镜另存为 {case / 'storyboard_with_assets.json'}"
        "（Iconify 给的是 SVG，代码里用 SVGMobject 加载并 set_color，否则黑底上看不清）"
    )


def cmd_code(a):
    case = Path(a.case).resolve()
    section = load_section(case, a.section)
    note = get_regenerate_note(a.attempt, MAX_REGENERATE_TRIES=10) if a.attempt > 1 else ""
    print(get_prompt3_code(regenerate_note=note, section=section, base_class=base_class))
    print(
        f"\n→ 代码写到 {case / (a.section + '.py')}，场景类名 {scene_name(a.section)}。"
        "开头两行写 `from manim import *` 和 `from teaching_scene import TeachingScene`，不要在节文件里再定义 TeachingScene。"
    )


def render_one(case, section_id, quality):
    code_file = case / f"{section_id}.py"
    if not code_file.exists():
        return False, f"{section_id}: 没有代码文件 {code_file}"
    if re.search(r"^\s*class\s+TeachingScene\b", code_file.read_text(encoding="utf-8"), re.M):
        return False, f"{section_id}: 节文件里重新定义了 TeachingScene，删掉它，改成 from teaching_scene import TeachingScene"
    scene = scene_name(section_id)
    log = case / "logs" / f"{section_id}_{quality}.log"
    log.parent.mkdir(exist_ok=True)
    sha = code_sha(case, section_id)
    # 每节用自己的 media 目录：manim 编译完公式会删掉 Tex 目录里所有非 .svg/.tex 文件，
    # 几节并行渲染时若共用一个 Tex 目录，会删掉别的进程还没转成 SVG 的 .dvi
    media_dir = case / "media" / section_id
    try:
        r = subprocess.run(
            ["manim", f"-q{quality}", "--media_dir", str(media_dir), code_file.name, scene],
            cwd=case, capture_output=True, text=True, timeout=RENDER_TIMEOUT[quality],
        )
    except subprocess.TimeoutExpired:
        return False, f"{section_id}: 渲染超过 {RENDER_TIMEOUT[quality]} 秒，已中止"
    log.write_text(r.stdout + r.stderr, encoding="utf-8")
    video = media_dir / "videos" / section_id / QUALITY_DIR[quality] / f"{scene}.mp4"
    if r.returncode != 0 or not video.exists():
        tail = "\n".join((r.stdout + r.stderr).splitlines()[-60:])
        return False, f"{tail}\n{section_id}: 渲染失败（返回码 {r.returncode}），完整日志 {log}"
    ok = {"sha256": sha, "video": str(video), "duration": duration(video)}
    write_json(ok_record(case, section_id, quality), ok)
    return True, f"{section_id}: OK {video}（{ok['duration']:.1f} 秒）"


def cmd_render(a):
    case = Path(a.case).resolve()
    write_teaching_scene(case)
    ids = [s["id"] for s in storyboard_sections(case)] if a.section == "all" else [a.section]
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        results = list(pool.map(lambda sid: render_one(case, sid, a.quality), ids))
    for _, message in results:
        print(message)
    if not all(ok for ok, _ in results):
        sys.exit(1)


def draw_grid(img):
    from PIL import Image, ImageDraw, ImageFont

    w, h = img.size
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=max(10, h // 36))

    def px(x, y):
        return (x + FRAME_W / 2) / FRAME_W * w, (FRAME_H / 2 - y) / FRAME_H * h

    for i, row in enumerate(ROWS):
        for j, col in enumerate(COLS):
            cx, cy = 0.5 + j, 2.2 - i  # 与 prompts/base_class.py 里 self.grid 的格子中心相同
            x0, y0 = px(cx - 0.5, cy + 0.5)
            x1, y1 = px(cx + 0.5, cy - 0.5)
            d.rectangle([x0, y0, x1, y1], outline=(90, 160, 230, 110))
            d.text((x0 + 3, y0 + 2), row + col, fill=(90, 160, 230, 190), font=font)
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def make_sheets(video, out_dir, every):
    from PIL import Image, ImageChops, ImageDraw, ImageFont

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.png"):
        old.unlink()
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf", f"fps=1/{every}", str(out_dir / "raw_%04d.png")],
        check=True,
    )
    # 最后一帧单独取：-sseof 离结尾太近时 ffmpeg 可能一帧都不出却仍返回 0，所以从倒数 1 秒开始解码、只留最后一帧
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-sseof", "-1", "-i", str(video), "-update", "1", str(out_dir / "raw_last.png")],
        check=True,
    )
    raws = sorted(out_dir.glob("raw_0*.png"))
    labels = [f"t={i * every:g}s" for i in range(len(raws))]
    if (out_dir / "raw_last.png").exists():
        raws.append(out_dir / "raw_last.png")
        labels.append("end")

    kept, prev = [], None
    for raw, label in zip(raws, labels):
        img = Image.open(raw).convert("RGB")
        if prev is not None:
            # 和上一张保留帧相比，明显变化（灰度差 > 30）的像素不到 50 个就跳过，基本是 self.wait 期间的静止画面
            hist = ImageChops.difference(img, prev).convert("L").histogram()
            if sum(hist[31:]) < 50:
                continue
        prev = img
        framed = draw_grid(img)
        framed.save(out_dir / f"frame_{label.replace('=', '')}.png")
        kept.append((framed, label))
    for raw in raws:
        raw.unlink()

    tw, th, gap, per_row, per_sheet = 640, 360, 6, 3, 6
    font = ImageFont.load_default(size=22)
    sheets = []
    for k in range(0, len(kept), per_sheet):
        chunk = kept[k:k + per_sheet]
        rows = (len(chunk) + per_row - 1) // per_row
        sheet = Image.new("RGB", (per_row * tw + (per_row - 1) * gap, rows * th + (rows - 1) * gap), (70, 70, 70))
        d = ImageDraw.Draw(sheet)
        for n, (img, label) in enumerate(chunk):
            x, y = (n % per_row) * (tw + gap), (n // per_row) * (th + gap)
            sheet.paste(img.resize((tw, th)), (x, y))
            d.text((x + 8, y + th - 30), label, fill=(255, 225, 0), font=font)
        path = out_dir / f"sheet_{k // per_sheet + 1}.png"
        sheet.save(path)
        sheets.append(path)
    return sheets


def cmd_critic(a):
    case = Path(a.case).resolve()
    video = current_video(case, a.section, "l")
    if video is None:
        sys.exit(f"{a.section} 没有当前代码渲染出的 480p 视频，先运行 render")
    section = load_section(case, a.section)
    extractor = GridPositionExtractor()
    code = (case / f"{a.section}.py").read_text(encoding="utf-8")
    table = extractor.generate_position_table(extractor.extract_grid_positions(code))
    print(get_prompt4_layout_feedback(section=section, position_table=table))
    out_dir = case / "critic" / f"{a.section}_r{a.round}"
    sheets = make_sheets(video, out_dir, a.every)
    print(
        f"\n原版把整段视频连同 assets/reference/GRID.png 发给 Gemini；这里换成抽帧拼图："
        f"每 {a.every:g} 秒一帧，去掉了静止重复的帧，叠了 A1–F6 网格，格子左下角是时间。逐张用 Read 看："
    )
    for sheet in sheets:
        print(sheet)
    print(f"（单帧原图也在 {out_dir}，要看细节时读单帧）")
    print(f"\n→ 按上面的 JSON 格式把反馈写到 {case / 'critic' / f'{a.section}_r{a.round}.json'}")


def cmd_merge(a):
    case = Path(a.case).resolve()
    meta = load_json(case / "meta.json")
    videos, missing = [], []
    for s in storyboard_sections(case):
        video = current_video(case, s["id"], a.quality)
        if video is None:
            missing.append(s["id"])
        else:
            videos.append(video)
    if missing and not a.skip_missing:
        sys.exit(
            f"这些节没有当前代码渲染出的 {QUALITY_DIR[a.quality]} 视频：{missing}。"
            "先 render；确实修不好的节可加 --skip-missing 跳过（原版也是跳过失败的节）"
        )
    if not videos:
        sys.exit("没有可拼接的视频")
    video_list = case / "video_list.txt"
    video_list.write_text("".join(f"file '{v}'\n" for v in videos), encoding="utf-8")
    suffix = "" if a.quality == "l" else f"_{QUALITY_DIR[a.quality]}"
    out = case / f"{meta['safe_name']}{suffix}.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(video_list), "-c", "copy", str(out)],
        check=True,
    )
    skipped = f"，跳过了 {missing}" if missing else ""
    print(f"成片 {out}（{duration(out):.1f} 秒，{len(videos)} 节{skipped}）")


def main():
    p = argparse.ArgumentParser(description="Code2Video Claude 版辅助脚本")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="建主题目录，打印大纲 prompt")
    s.add_argument("topic")
    s.add_argument("--name", help="目录名用的英文名；主题不是英文时必须给")
    s.add_argument("--idx", type=int, default=0)
    s.add_argument("--duration", type=int, default=5, help="视频总时长（分钟），原版固定为 5")
    s.add_argument("--source", action="append", help="素材文档（文章、笔记等）的路径，可重复给多个；不给就只按主题做")
    s.add_argument("--cases", default=str(DEFAULT_CASES))
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("status", help="看一个主题做到哪一步了")
    s.add_argument("case")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("storyboard", help="打印分镜 prompt")
    s.add_argument("case")
    s.set_defaults(func=cmd_storyboard)

    s = sub.add_parser("assets", help="打印挑图标关键词的 prompt")
    s.add_argument("case")
    s.set_defaults(func=cmd_assets)

    s = sub.add_parser("icons", help="从 Iconify 下载图标，打印放置图标的 prompt")
    s.add_argument("case")
    s.add_argument("keywords", nargs="+")
    s.set_defaults(func=cmd_icons)

    s = sub.add_parser("code", help="打印某一节的代码 prompt")
    s.add_argument("case")
    s.add_argument("section")
    s.add_argument("--attempt", type=int, default=1, help="大于 1 时加上原版的重新生成提示")
    s.set_defaults(func=cmd_code)

    s = sub.add_parser("render", help="渲染某一节；section 写 all 则并行渲染所有节")
    s.add_argument("case")
    s.add_argument("section")
    s.add_argument("--quality", choices=list(QUALITY_DIR), default="l")
    s.add_argument("--jobs", type=int, default=8)
    s.set_defaults(func=cmd_render)

    s = sub.add_parser("critic", help="打印布局检查 prompt，生成叠了网格的抽帧拼图")
    s.add_argument("case")
    s.add_argument("section")
    s.add_argument("--round", type=int, default=1)
    s.add_argument("--every", type=float, default=1.0, help="每隔几秒抽一帧")
    s.set_defaults(func=cmd_critic)

    s = sub.add_parser("merge", help="按分镜顺序拼接成片")
    s.add_argument("case")
    s.add_argument("--quality", choices=list(QUALITY_DIR), default="l")
    s.add_argument("--skip-missing", action="store_true")
    s.set_defaults(func=cmd_merge)

    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
