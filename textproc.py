# -*- coding: utf-8 -*-
"""长文本 → 可合成的段落计划。

职责：
  1. 把 markdown / txt 洗成能念的句子（表格、链接、代码块、列表符号都处理掉）
  2. 按标题和空行切段
  3. 认语气：行内（温柔）只管一句；单独一行的（温柔）管到下一个指令行
  4. 把同语气的连续句子打包成「片」，一片一次请求（省掉每次请求的固定开销）
"""
import hashlib
import re

import tones

HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s*(.*?)\s*$")
DIRECTIVE_RE = re.compile(r"^\s*[（(]\s*([^（）()]{1,20}?)\s*[）)]\s*[。.]?\s*$")
BRACKET_RE = re.compile(r"[（(]([^（）()]{0,40})[）)]")
SPLIT_RE = re.compile(r"(?<=[。！？!?…；;])")

MAX_CHUNK_SENTS = 10      # 一片最多几句
MAX_CHUNK_CHARS = 180     # 一片最多多少字


def _clean_inline(s):
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)            # 图片
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)         # 链接留文字
    s = re.sub(r"`([^`]*)`", r"\1", s)                     # 行内代码
    s = re.sub(r"(\*\*|__)(.+?)\1", r"\2", s)              # 粗体
    s = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)                     # 删除线
    s = re.sub(r"<[^>\n]{1,60}>", "", s)                   # 行内 html
    s = s.replace("&nbsp;", " ").replace("&amp;", "&")
    s = s.replace("&lt;", "<").replace("&gt;", ">")
    return s.strip()


def parse_document(source):
    """md / txt → [{"title": str|None, "lines": [str]}]，空段丢掉。

    标题只在空行后仍无正文时保留给下一段，避免 `# 标题` + 空行 把标题吃掉。
    """
    blocks = []
    cur = {"title": None, "lines": []}
    in_code = False

    def flush(keep_title=False):
        nonlocal cur
        if cur["lines"]:
            blocks.append({"title": cur["title"], "lines": cur["lines"]})
            cur = {"title": None, "lines": []}
        elif not keep_title:
            cur = {"title": None, "lines": []}

    for raw in source.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue

        m = HEADING_RE.match(line)
        if m:
            flush()
            cur = {"title": _clean_inline(m.group(2)) or None, "lines": []}
            continue

        if not stripped:
            flush(keep_title=True)
            continue

        if re.fullmatch(r"\s*([-*_=]\s*){3,}\s*", line):
            continue
        if re.fullmatch(r"[\s|:\-]+", line) and line.count("|") >= 2:
            continue
        if stripped.startswith("|") and stripped.count("|") >= 2:
            cells = [_clean_inline(c) for c in stripped.strip("|").split("|")]
            cells = [c for c in cells if c]
            if cells:
                cur["lines"].append("、".join(cells))
            continue

        line = re.sub(r"^\s{0,3}>\s?", "", line)
        line = re.sub(r"^\s*[-*+]\s+", "", line)
        line = re.sub(r"^\s*\d+[.)、]\s*", "", line)
        line = _clean_inline(line)
        if line:
            cur["lines"].append(line)

    flush()
    return [b for b in blocks if b["lines"]]


def _has_word(s):
    for ch in s:
        if "\u4e00" <= ch <= "\u9fff" or ch.isalnum():
            return True
    return False


def split_sentences(text):
    out = []
    for line in text.replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in SPLIT_RE.split(line) if p.strip()]
        buf = ""
        for p in parts:
            if not _has_word(BRACKET_RE.sub("", p).strip()):
                buf += p
                continue
            out.append(buf + p)
            buf = ""
        if buf:
            if out:
                out[-1] += buf
            else:
                out.append(buf)
    return out


def resolve_spec(word, k=1.0):
    """词 → 语气规格；认不出来返回 None。"""
    if not word:
        return None
    pid, p, matched, mode = tones.resolve(word)
    if not pid:
        return None
    if abs(k - 1.0) > 0.001:
        p = tones.params_from(pid, k)
    return {"word": word, "k": k, "pid": pid, "label": p["label"], "how": mode}


def spec_key(spec):
    if not spec:
        return ("none", 1.0)
    return (spec.get("pid"), round(float(spec.get("k", 1.0)), 2))


def spec_params(spec, globals_):
    """规格 + 全局偏移 → 真正发给 GSV 的参数。"""
    if spec:
        p = tones.params_from(spec["pid"], float(spec.get("k", 1.0)))
    else:
        p = tones.neutral_params()
    p["speed"] = round(p["speed"] * globals_.get("speed", 1.0), 3)
    p["pause"] = round(p["pause"] * globals_.get("pause_scale", 1.0), 2)
    p["gain"] = round(p["gain"] + globals_.get("gain_db", 0.0), 2)
    p["temp"] = round(max(0.5, min(1.4, p["temp"] + globals_.get("temp_bias", 0.0))), 3)
    return p


def build_plan(source, globals_=None, default_tone=None, overrides=None):
    """源文本 → 计划。

    default_tone: 全文兜底语气词，如 "温柔"
    overrides: {句子全局序号: {"word","k"}} —— 界面里逐句拖上去的积木
    """
    blocks = parse_document(source)
    cur_spec = resolve_spec(default_tone) if default_tone else None
    paragraphs = []
    sidx = 0

    for bi, blk in enumerate(blocks):
        sents = []
        for line in blk["lines"]:
            d = DIRECTIVE_RE.match(line)
            if d:
                spec = resolve_spec(d.group(1))
                if spec:
                    cur_spec = spec
                continue

            # 行首的（温柔）管整行：把它当这一行的默认，而不是只管第一句
            line_spec = None
            body = line
            m = re.match(r"^[（(]\s*([^（）()]{1,20}?)\s*[）)]\s*(.+)$", line)
            if m:
                line_spec = resolve_spec(m.group(1))
                body = m.group(2)

            for raw_sent in split_sentences(body):
                b = BRACKET_RE.search(raw_sent)
                spec = None
                if b:
                    spec = resolve_spec(b.group(1))
                if spec is None:
                    spec = line_spec or cur_spec
                ov = (overrides or {}).get(sidx)
                if ov:
                    spec = resolve_spec(ov.get("word", ""), float(ov.get("k", 1.0))) or spec
                text = BRACKET_RE.sub("", raw_sent).strip()
                if not _has_word(text):
                    continue
                if text[-1] not in "。！？!?…；;":
                    text += "。"
                sents.append({"text": text, "spec": spec, "index": sidx})
                sidx += 1
        if not sents:
            continue
        paragraphs.append({
            "index": len(paragraphs),
            "title": blk.get("title") or "第%d段" % (len(paragraphs) + 1),
            "sentences": sents,
        })

    for para in paragraphs:
        para["chunks"] = _pack(para["sentences"])

    return {
        "hash": hashlib.sha1(source.encode("utf-8")).hexdigest()[:16],
        "source_len": len(source),
        "default_tone": default_tone,
        "globals": dict(globals_ or {}),
        "paragraphs": paragraphs,
        "sentences": sidx,
        "chunks": sum(len(p["chunks"]) for p in paragraphs),
    }


def _pack(sentences):
    """把同语气、相邻的句子打成片。"""
    chunks = []
    cur = None
    for s in sentences:
        key = spec_key(s["spec"])
        if (cur and key == cur["key"]
                and len(cur["sentences"]) < MAX_CHUNK_SENTS
                and len(cur["text"]) + len(s["text"]) <= MAX_CHUNK_CHARS):
            cur["sentences"].append(s)
            cur["text"] += s["text"]
        else:
            cur = {"key": key, "spec": s["spec"], "sentences": [s], "text": s["text"]}
            chunks.append(cur)
    for i, c in enumerate(chunks):
        c["index"] = i
        c["label"] = (c["spec"] or {}).get("label") or "中性"
    return chunks


def estimate_plan(plan, cfg=None):
    """粗估总时长与耗时，用来给进度条一个分母。"""
    total_chars = sum(len(s["text"]) for p in plan["paragraphs"] for s in p["sentences"])
    secs = total_chars / 4.6          # 中文约 4.6 字/秒
    fixed = 1.7 * plan["chunks"]      # 每次请求的固定开销
    infer = total_chars / 30.0        # 粗略推理耗时
    return {"audio_seconds": round(secs, 1), "wall_seconds": round(fixed + infer, 1)}
