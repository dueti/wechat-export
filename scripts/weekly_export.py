#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按周导出一个聊天：导出 → 体检 → 写进归档目录 → 打 zip → 校验 → 出报告。一条命令跑完。

用法:
  python3 weekly_export.py "群名" --archive <归档目录> [--week this|last|YYYY-MM-DD]
                           [--username xxx@chatroom] [--zip-dir ~/Desktop] [--zip-prefix 前缀]
                           [--tz Asia/Shanghai] [--no-zip] [--force]

做的事（顺序固定，任何一步失败都直接报错退出，不会留下半成品）:
  1. 按 --tz（默认北京时间）算出那一周的周一~周日，导出到临时目录
  2. 归档目录下有「语音整理/」时，把属于这一周的人工转写回填进去
  3. 体检：哪些语音还没有转文字、哪些图片是白板或只有缩略图、哪些附件只有占位
  4. 归档目录里已有这一周的文件时先逐行对比：只是末尾新增、或语音占位被补上文字，才覆盖；
     旧文件里有别的内容会被改掉（比如手工插进去的转写）就停下，列出这些行，加 --force 才覆盖
  5. 写 <归档目录>/<周一>至<周日>.md，图片进 <归档目录>/img/（按内容 MD5 命名，多周共用）
  6. 打 zip：<zip-dir>/<前缀>_<YYYYMMDD>-<YYYYMMDD>.zip，内含 <群名>.md + img/；校验完整性，
     并确认 zip 里的 md 与归档里的逐字节一致
  7. 打印报告。最后一段「需要你处理」就是要转告用户的全部内容

退出码: 0 正常（包括有语音待补）；1 出错；2 因第 4 步拒绝覆盖。
"""
import argparse
import difflib
import glob
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import date, datetime, timedelta

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WEEKDAYS = "一二三四五六日"

RE_DAY = re.compile(r"^## (\d{4}-\d{2}-\d{2})")
RE_HEAD = re.compile(r"^\*\*(.+?)\*\*\s+`(\d{2}:\d{2})`")
RE_VOICE = re.compile(r"^\[语音(?: (\d+)s)?(·微信转文字)?\]\s*$")
RE_IMG = re.compile(r"!\[\[img/([0-9a-f]{32})\.(\w+)\]\]")
RE_IMG_REF = re.compile(r"img/[0-9a-f]{32}\.\w+")
RE_ATTACH = re.compile(r"^\[(图片|视频|文件|视频号|聊天记录)\]?")


def die(msg, code=1):
    print(f"\n✗ {msg}", file=sys.stderr)
    sys.exit(code)


def week_range(spec, today):
    """返回那一周的 (周一, 周日)。spec: this / last / 那一周里的任意一天 YYYY-MM-DD。"""
    if spec == "this":
        anchor = today
    elif spec == "last":
        anchor = today - timedelta(days=7)
    else:
        try:
            anchor = datetime.strptime(spec, "%Y-%m-%d").date()
        except ValueError:
            die(f"--week 只能是 this、last 或 YYYY-MM-DD，收到：{spec}")
    mon = anchor - timedelta(days=anchor.weekday())
    return mon, mon + timedelta(days=6)


def read_lines(path):
    return io.open(path, encoding="utf-8").read().split("\n")


def scan(lines):
    """扫一遍成品 md，返回语音、图片、附件占位三张清单。"""
    day = who = None
    voices, images, attach = [], [], []
    for i, line in enumerate(lines):
        m = RE_DAY.match(line)
        if m:
            day = m.group(1)
            continue
        m = RE_HEAD.match(line)
        if m:
            who = (m.group(1), m.group(2))
            continue
        if who is None:
            continue
        m = RE_VOICE.match(line)
        if m:
            voices.append({"day": day, "time": who[1], "sender": who[0],
                           "secs": m.group(1), "has_text": bool(m.group(2))})
            continue
        m = RE_IMG.search(line)
        if m:
            images.append({"day": day, "time": who[1], "sender": who[0],
                           "md5": m.group(1), "ext": m.group(2)})
            continue
        m = RE_ATTACH.match(line)
        if m:
            kind = m.group(1)
            expanded = 0
            if kind == "聊天记录":
                j = i + 1
                while j < len(lines) and lines[j].startswith("> "):
                    expanded += lines[j].startswith("> **")
                    j += 1
            attach.append({"day": day, "time": who[1], "sender": who[0], "kind": kind,
                           "text": line.strip()[:70], "expanded": expanded})
    return voices, images, attach


def check_images(images, img_dir, username):
    """逐张查：白板/纯色（解码取错码流的典型症状）、本地只有缩略图（没点开过）。"""
    try:
        from PIL import Image, ImageStat
    except Exception:
        Image = None
    attach_dir = None
    try:
        sys.path.insert(0, SCRIPT_DIR)
        import export_images as EI
        wx = EI.resolve_wxid_dir()
        cand = os.path.join(wx, "msg", "attach", hashlib.md5(username.encode()).hexdigest())
        if os.path.isdir(cand):
            attach_dir = cand
    except Exception:
        pass

    problems = []
    for im in images:
        path = os.path.join(img_dir, f"{im['md5']}.{im['ext']}")
        if not os.path.isfile(path):
            problems.append((im, "文件缺失"))
            continue
        if Image is not None:
            try:
                g = Image.open(path).convert("L")
                g.thumbnail((400, 400))
                hist = g.histogram()
                edge = (sum(hist[245:]) + sum(hist[:10])) / float(sum(hist))
                if ImageStat.Stat(g).stddev[0] < 12 or edge > 0.995:
                    problems.append((im, "白板/纯色"))
                    continue
            except Exception:
                problems.append((im, "打不开"))
                continue
        if attach_dir:
            variants = [os.path.basename(p)[32:-4] or "原图"
                        for p in glob.glob(os.path.join(attach_dir, "*", "Img", im["md5"] + "*.dat"))]
            if variants and "原图" not in variants and "_h" not in variants:
                problems.append((im, "只有缩略图"))
    return problems, Image is not None, attach_dir is not None


RE_QUOTE_NAME = re.compile(r"> _[^:：_]{1,40}[:：]\s*")


def _norm(line):
    """对比用的归一化：抹掉会自己变的东西——群友昵称（改名后整周的发送者都会变）、图片后缀。"""
    s = line.rstrip()
    m = RE_HEAD.match(s)
    if m:
        return "\x00HEAD `%s`%s" % (m.group(2), RE_QUOTE_NAME.sub("> _", s[m.end():]))
    m = RE_IMG.search(s)
    if m:
        return "\x00IMG " + m.group(1)
    return s


def unsafe_changes(old_lines, new_lines):
    """旧文件里会被改掉或删掉的行。空列表 = 可以放心覆盖。

    不算在内的：语音占位被补上文字、群友改昵称、图片后缀变化、页头统计行、空行。
    """
    bad = []
    sm = difflib.SequenceMatcher(None, [_norm(x) for x in old_lines],
                                 [_norm(x) for x in new_lines], autojunk=False)
    for tag, i1, i2, _j1, _j2 in sm.get_opcodes():
        if tag in ("equal", "insert"):
            continue
        for k in range(i1, i2):
            s = old_lines[k].strip()
            if not s or k == 2:                 # 空行、页头统计行
                continue
            m = RE_VOICE.match(s)
            if m and not m.group(2):            # 还空着的语音占位，被补上文字属正常
                continue
            bad.append((k + 1, s[:90]))
    return bad


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fmt_day(day):
    d = datetime.strptime(day, "%Y-%m-%d").date()
    return f"{d.strftime('%m-%d')} 周{WEEKDAYS[d.weekday()]}"


def main():
    ap = argparse.ArgumentParser(description="按周导出聊天记录：导出、体检、归档、打包、校验、报告")
    ap.add_argument("chat", help="群聊或联系人名称（成品标题和 zip 里的 md 文件名用它）")
    ap.add_argument("--archive", required=True, help="归档目录：周文件和 img/ 写到这里")
    ap.add_argument("--week", default="this", help="this（默认）/ last / 那一周里任意一天 YYYY-MM-DD")
    ap.add_argument("--username", help="聊天 ID（xxx@chatroom / wxid_xxx）。群名会变时用它定位")
    ap.add_argument("--tz", default="Asia/Shanghai", help="日期分界和消息时间用的时区（默认北京时间）")
    ap.add_argument("--zip-dir", default="~/Desktop", help="zip 放哪（默认桌面）")
    ap.add_argument("--zip-prefix", help="zip 文件名前缀（默认用群名）")
    ap.add_argument("--no-zip", action="store_true", help="只写归档，不打 zip")
    ap.add_argument("--force", action="store_true", help="旧周文件里有会被改掉的内容时也覆盖")
    args = ap.parse_args()

    os.environ["TZ"] = args.tz
    time.tzset()
    now = datetime.now()
    mon, sun = week_range(args.week, now.date())
    if mon > now.date():
        die(f"这一周（{mon} 起）还没开始")
    complete = now.date() > sun

    archive = os.path.abspath(os.path.expanduser(args.archive))
    if not os.path.isdir(archive):
        die(f"归档目录不存在：{archive}（先确认路径，别让脚本新建一个空壳目录）")
    week_name = f"{mon}至{sun}"
    target = os.path.join(archive, week_name + ".md")
    img_dir = os.path.join(archive, "img")

    sys.path.insert(0, SCRIPT_DIR)
    import wechat_export as WE
    safe = WE.safe_name(args.chat)

    print(f"周范围 {mon} ~ {sun}（{args.tz}，现在 {now.strftime('%m-%d %H:%M')}）"
          + ("" if complete else "，这一周还没过完，导到当前为止"))

    work = tempfile.mkdtemp(prefix="wx_weekly_")
    try:
        # 1) 导出到临时目录
        cmd = [sys.executable, os.path.join(SCRIPT_DIR, "wechat_export.py"), args.chat,
               "--since", str(mon), "--until", str(sun), "--out", work, "--no-voice-backfill"]
        if args.username:
            cmd += ["--username", args.username]
        r = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy())
        fresh = os.path.join(work, safe + ".md")
        if r.returncode != 0 or not os.path.isfile(fresh):
            die("导出失败：\n" + ((r.stderr or "") + (r.stdout or "")).strip()[-800:])
        for line in r.stdout.splitlines():
            if line.startswith(("图片结果", "格式化完成")):
                print("  " + line.split(" → ")[0])
        username = args.username
        if not username:
            m = re.search(r"username = (\S+)", r.stdout)
            username = m.group(1) if m else ""

        # 页头标上时区，免得日后分不清
        lines = read_lines(fresh)
        tz_note = "时间均为北京时间" if args.tz == "Asia/Shanghai" else f"时区 {args.tz}"
        if len(lines) > 2 and lines[2].startswith("> ") and tz_note not in lines[2]:
            lines[2] = lines[2].rstrip() + " | " + tz_note
        io.open(fresh, "w", encoding="utf-8").write("\n".join(lines))

        # 2) 人工转写回填（只动这一周的日期分节）
        voice_dir = os.path.join(archive, "语音整理")
        filled = 0
        if os.path.isdir(voice_dir):
            import voice_backfill as VB
            for name in sorted(os.listdir(voice_dir)):
                if not name.endswith(".md") or name == "README.md":
                    continue
                d, entries = VB.parse_voice_page(os.path.join(voice_dir, name))
                if not entries or not (str(mon) <= d <= str(sun)):
                    continue
                res = VB.backfill(fresh, entries, d)
                if res:
                    filled += res[0]
            lines = read_lines(fresh)

        # 3) 体检
        voices, images, attach = scan(lines)
        fresh_img = os.path.join(work, "img")
        img_problems, has_pil, has_attach = check_images(images, fresh_img, username)
        missing_voice = [v for v in voices if not v["has_text"]]
        unresolved = [a for a in attach if a["kind"] == "图片"]

        # 4) 与已有周文件对比
        existed = os.path.isfile(target)
        added = 0
        if existed:
            old = read_lines(target)
            bad = unsafe_changes(old, lines)
            added = len(lines) - len(old)
            if bad and not args.force:
                print(f"\n✗ 已有的 {week_name}.md 里有 {len(bad)} 行会被改掉，没有覆盖。这些行是：")
                for no, s in bad[:20]:
                    print(f"    第 {no} 行: {s}")
                if len(bad) > 20:
                    print(f"    …… 另有 {len(bad) - 20} 行")
                print("  群友改昵称、图片后缀变化已经忽略，剩下的多半是手工加进去的内容"
                      "（比如音频文件的转写），或消息被撤回。\n"
                      "  把这些行原样转告用户，由用户决定；用户确认可以丢掉再加 --force。")
                sys.exit(2)

        # 5) 写归档
        os.makedirs(img_dir, exist_ok=True)
        refs = sorted(set(RE_IMG_REF.findall("\n".join(lines))))
        for ref in refs:
            src = os.path.join(work, ref)
            dst = os.path.join(archive, ref)
            if not os.path.isfile(src):
                die(f"导出里缺图片 {ref}")
            if not os.path.isfile(dst) or md5_file(src) != md5_file(dst):
                shutil.copyfile(src, dst)
        tmp_target = target + ".tmp"
        io.open(tmp_target, "w", encoding="utf-8").write("\n".join(lines))
        os.replace(tmp_target, target)
        for ref in refs:
            if not os.path.isfile(os.path.join(archive, ref)):
                die(f"归档里缺图片 {ref}")

        # 6) 打 zip 并校验
        zip_path = None
        if not args.no_zip:
            zip_dir = os.path.abspath(os.path.expanduser(args.zip_dir))
            os.makedirs(zip_dir, exist_ok=True)
            prefix = WE.safe_name(args.zip_prefix) if args.zip_prefix else safe
            stem = f"{prefix}_{mon.strftime('%Y%m%d')}-{sun.strftime('%Y%m%d')}"
            zip_path = os.path.join(zip_dir, stem + ".zip")
            tmp_zip = zip_path + ".tmp"
            with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(target, f"{stem}/{safe}.md")
                for ref in refs:
                    z.write(os.path.join(archive, ref), f"{stem}/{ref}")
            with zipfile.ZipFile(tmp_zip) as z:
                if z.testzip() is not None:
                    die("zip 校验失败")
                if z.read(f"{stem}/{safe}.md") != open(target, "rb").read():
                    die("zip 里的 md 与归档不一致")
                if sum(1 for n in z.namelist() if "/img/" in n) != len(refs):
                    die("zip 里的图片数与引用数对不上")
            os.replace(tmp_zip, zip_path)

        # 7) 报告
        msgs = sum(1 for line in lines if RE_HEAD.match(line))
        last = None
        day = None
        for line in lines:
            m = RE_DAY.match(line)
            if m:
                day = m.group(1)
            m = RE_HEAD.match(line)
            if m:
                last = (day, m.group(2))
        print("\n===== 报告 =====")
        print(f"消息 {msgs} 条" + (f"，最后一条 {fmt_day(last[0])} {last[1]}" if last else ""))
        if existed:
            print(f"归档里原有这一周的文件，已更新（比原来多 {added} 行，原有内容未被改动）"
                  if added >= 0 else "归档里原有这一周的文件，已覆盖")
        print(f"\n语音 {len(voices)} 条：{len(voices) - len(missing_voice)} 条有文字，{len(missing_voice)} 条缺文字"
              + (f"（其中 {filled} 条来自「语音整理/」人工转写）" if filled else ""))
        by_day = {}
        for v in voices:
            by_day.setdefault(v["day"], []).append(v)
        for d in sorted(by_day):
            vs = by_day[d]
            ok = sum(1 for v in vs if v["has_text"])
            print(f"  {fmt_day(d)}: {len(vs)} 条（{', '.join(v['time'] for v in vs)}），{ok} 条有文字")

        notes = []
        if not has_pil:
            notes.append("没装 Pillow，跳过了白板检查")
        if not has_attach:
            notes.append("找不到微信附件目录，跳过了缩略图检查")
        print(f"\n图片 {len(images)} 张：{len(img_problems)} 张有问题，{len(unresolved)} 张没解出"
              + (f"（{'；'.join(notes)}）" if notes else ""))
        for im, why in img_problems:
            print(f"  {fmt_day(im['day'])} {im['time']} {im['sender']}: {why}")
        for a in unresolved:
            print(f"  {fmt_day(a['day'])} {a['time']} {a['sender']}: 没解出")

        rest = [a for a in attach if a["kind"] != "图片"]
        if rest:
            print("\n只有占位、没有本体的内容（脚本不导这些，照实转告即可）:")
            for a in rest:
                extra = f"（已展开 {a['expanded']} 条）" if a["kind"] == "聊天记录" else ""
                print(f"  {fmt_day(a['day'])} {a['time']} {a['sender']}: {a['text']}{extra}")

        print(f"\n周文件: {target}")
        if zip_path:
            print(f"zip:    {zip_path}（{os.path.getsize(zip_path) / 1048576:.1f}MB，已校验，内含 md 与归档一致）")

        print("\n===== 需要你处理 =====")
        todo = False
        if missing_voice:
            todo = True
            print(f"在 Mac 微信里把下面 {len(missing_voice)} 条语音点一下「转文字」，等文字完全显示，再重跑同一条命令：")
            for v in missing_voice:
                print(f"  {fmt_day(v['day'])} {v['time']} {v['sender']} {v['secs'] or '?'}s")
        thumbs = [(im, why) for im, why in img_problems if why == "只有缩略图"]
        if thumbs:
            todo = True
            print(f"在 Mac 微信里把下面 {len(thumbs)} 张图点开看一眼（让微信缓存原图），再重跑同一条命令：")
            for im, _ in thumbs:
                print(f"  {fmt_day(im['day'])} {im['time']} {im['sender']}")
        blanks = [(im, why) for im, why in img_problems if why != "只有缩略图"]
        if blanks or unresolved:
            todo = True
            print(f"有 {len(blanks) + len(unresolved)} 张图片异常（见上面图片一节），这是导出问题，不是缓存问题，需要排查脚本。")
        if not complete:
            print("这一周还没过完。周日之后想要完整版，用 --week last 重跑一次。")
        if not todo:
            print("没有需要补的。")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
