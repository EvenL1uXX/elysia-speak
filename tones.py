# -*- coding: utf-8 -*-
"""把（）里的形容词翻译成 GPT-SoVITS 的采样参数。

语气只有这几个真实杠杆（api_v2 没有情绪参数）：
  speed  语速      temp  采样温度（越高越活、越飘）
  top_k  候选收窄  top_p 核采样
  gain   这一句的音量（dB，拼接时施加）
  pause  这一句后面的停顿（秒）
"""

NEUTRAL = {
    "speed": 1.0, "temp": 1.0, "top_k": 15, "top_p": 1.0,
    "gain": 0.0, "pause": 0.35,
}

# 每个预设相对 NEUTRAL 的偏移，强度词会把它放大/缩小
PROFILES = {
    "gentle":   {"label": "温柔", "speed": 0.90, "temp": 0.90, "top_k": 12, "top_p": 0.95, "gain": -2.0, "pause": 0.40},
    "whisper":  {"label": "低语", "speed": 0.92, "temp": 0.85, "top_k": 10, "top_p": 0.90, "gain": -7.0, "pause": 0.32},
    "happy":    {"label": "开心", "speed": 1.08, "temp": 1.06, "top_k": 18, "top_p": 1.00, "gain": 1.0,  "pause": 0.20},
    "playful":  {"label": "俏皮", "speed": 1.05, "temp": 1.08, "top_k": 20, "top_p": 1.00, "gain": 0.0,  "pause": 0.22},
    "serious":  {"label": "认真", "speed": 0.92, "temp": 0.82, "top_k": 10, "top_p": 0.92, "gain": 0.0,  "pause": 0.50},
    "calm":     {"label": "平静", "speed": 0.96, "temp": 0.86, "top_k": 12, "top_p": 0.95, "gain": 0.0,  "pause": 0.42},
    "sad":      {"label": "低落", "speed": 0.85, "temp": 0.80, "top_k": 8,  "top_p": 0.90, "gain": -2.0, "pause": 0.55},
    "shy":      {"label": "害羞", "speed": 0.94, "temp": 0.90, "top_k": 12, "top_p": 0.95, "gain": -2.0, "pause": 0.42},
    "surprised":{"label": "惊讶", "speed": 1.02, "temp": 1.02, "top_k": 16, "top_p": 1.00, "gain": 1.5,  "pause": 0.30},
    "annoyed":  {"label": "嗔怪", "speed": 0.98, "temp": 0.96, "top_k": 14, "top_p": 1.00, "gain": 1.0,  "pause": 0.34},
    "sleepy":   {"label": "慵懒", "speed": 0.82, "temp": 0.86, "top_k": 10, "top_p": 0.92, "gain": -2.0, "pause": 0.60},
    "wistful":  {"label": "感慨", "speed": 0.90, "temp": 0.88, "top_k": 12, "top_p": 0.95, "gain": 0.0,  "pause": 0.50},
    "firm":     {"label": "坚定", "speed": 1.00, "temp": 0.86, "top_k": 11, "top_p": 0.95, "gain": 1.0,  "pause": 0.40},
    "flirty":   {"label": "撩人", "speed": 0.90, "temp": 0.96, "top_k": 14, "top_p": 0.98, "gain": -1.0, "pause": 0.40},
    "urgent":   {"label": "急促", "speed": 1.20, "temp": 1.00, "top_k": 14, "top_p": 1.00, "gain": 0.0,  "pause": 0.15},
    "loud":     {"label": "大声", "speed": 1.02, "temp": 1.00, "top_k": 15, "top_p": 1.00, "gain": 5.0,  "pause": 0.30},
}

LEXICON = {}
def _add(pid, *words):
    for w in words:
        LEXICON[w] = pid

_add("gentle", "温柔", "柔和", "轻声细语", "柔声", "细声", "放缓", "放轻", "安慰", "安抚", "呵护", "哄")
_add("whisper", "低语", "耳语", "悄声", "小声", "轻一点", "小声一点", "压低", "气声", "呢喃", "嘟囔")
_add("happy", "开心", "高兴", "愉快", "欢快", "雀跃", "兴奋", "激动", "活泼", "元气", "开朗", "欢欣", "欣喜")
_add("playful", "俏皮", "调皮", "开玩笑", "逗", "坏笑", "狡黠", "撒娇", "娇嗔", "打趣", "调侃", "俏丽", "笑", "轻笑", "笑着")
_add("serious", "认真", "郑重", "严肃", "正色", "庄重", "沉声", "郑重其事", "正经", "笃定")
_add("calm", "平静", "平淡", "淡淡", "冷静", "从容", "淡然", "平静地", "平稳")
_add("sad", "低落", "难过", "失落", "悲伤", "哀伤", "沮丧", "委屈", "郁闷", "心疼", "黯然")
_add("shy", "害羞", "羞涩", "脸红", "不好意思", "腼腆", "羞怯", "扭捏")
_add("surprised", "惊讶", "吃惊", "意外", "诧异", "震惊", "愣", "咦")
_add("annoyed", "生气", "不满", "嗔怪", "恼怒", "抱怨", "埋怨", "不悦", "嗔", "啧")
_add("sleepy", "慵懒", "懒散", "困", "倦怠", "软绵绵", "迷糊", "哈欠", "犯困", "敷衍")
_add("wistful", "感慨", "怀念", "回忆", "怅然", "叹息", "感叹", "惆怅", "遥想", "出神")
_add("firm", "坚定", "坚决", "肯定", "鼓励", "认真地说", "有力地", "斩钉截铁", "断言")
_add("flirty", "暧昧", "诱惑", "撩", "媚", "深情", "柔声细语", "亲昵", "甜", "腻")
_add("urgent", "急促", "着急", "匆忙", "慌乱", "急切", "连声")
_add("loud", "大声", "喊", "提高声音", "高声", "响亮", "嚷嚷")

# 强度修饰：乘在预设偏移上
INTENSITY = {
    "非常": 1.5, "特别": 1.45, "极其": 1.6, "超": 1.5, "太": 1.45,
    "很": 1.25, "挺": 1.2, "更": 1.3, "再": 1.25, "还要": 1.3, "越来越": 1.35,
    "有点": 0.65, "有些": 0.7, "稍微": 0.6, "略": 0.6, "些许": 0.65,
    "一点": 0.75, "一些": 0.8, "微微": 0.55, "轻轻地": 0.8,
}

# 匹配时要忽略的尾巴
TAILS = ("地", "的", "说", "说道", "说着", "语气", "地笑", "着", "一下", "点儿")


def _clean(word):
    w = (word or "").strip()
    for ch in "，,。.、；;：:！!？?～~… ":
        w = w.replace(ch, "")
    return w


def _intensity_of(word):
    k = 1.0
    for token, mul in INTENSITY.items():
        if token in word:
            k *= mul
    return max(0.4, min(1.6, k))


def _lerp(neutral, target, k):
    return neutral + (target - neutral) * k


def params_from(pid, intensity=1.0):
    base = NEUTRAL
    p = PROFILES[pid]
    return {
        "speed": round(_lerp(base["speed"], p["speed"], intensity), 3),
        "temp": round(_lerp(base["temp"], p["temp"], intensity), 3),
        "top_k": int(round(_lerp(base["top_k"], p["top_k"], intensity))),
        "top_p": round(_lerp(base["top_p"], p["top_p"], intensity), 3),
        "gain": round(_lerp(base["gain"], p["gain"], intensity), 2),
        "pause": round(_lerp(base["pause"], p["pause"], intensity), 2),
        "label": p["label"] if intensity >= 0.999 else "%s×%s" % (p["label"], round(intensity, 2)),
    }


def neutral_params():
    p = dict(NEUTRAL)
    p["label"] = "中性"
    return p


def resolve(word):
    """返回 (profile_id|None, params, matched_word, mode)

    mode: exact / contains / nearest / none
    """
    raw = _clean(word)
    if not raw:
        return None, neutral_params(), "", "none"

    k = _intensity_of(raw)

    # 去掉强度词和尾巴再匹配
    probe = raw
    for token in list(INTENSITY.keys()) + list(TAILS):
        probe = probe.replace(token, "")
    probe = probe.strip() or raw

    if probe in LEXICON:
        pid = LEXICON[probe]
        return pid, params_from(pid, k), probe, "exact"

    # 包含关系：取最长命中
    hits = [w for w in LEXICON if w in raw]
    if hits:
        best = max(hits, key=len)
        pid = LEXICON[best]
        return pid, params_from(pid, k), best, "contains"

    # 就近匹配
    import difflib
    pool = list(LEXICON.keys())
    close = difflib.get_close_matches(probe, pool, n=1, cutoff=0.45)
    if close:
        pid = LEXICON[close[0]]
        return pid, params_from(pid, k), close[0], "nearest"

    # 最后一招：公共字最多的词
    best_word, best_score = None, 0.0
    for w in pool:
        common = len(set(probe) & set(w))
        score = common / max(len(set(probe)), 1)
        if score > best_score:
            best_word, best_score = w, score
    if best_word and best_score >= 0.5:
        pid = LEXICON[best_word]
        return pid, params_from(pid, k), best_word, "nearest"

    return None, neutral_params(), "", "none"


def legend():
    """给界面用的词表：按预设分组。"""
    groups = {}
    for pid, p in PROFILES.items():
        groups[pid] = {"label": p["label"], "words": []}
    for word, pid in LEXICON.items():
        groups[pid]["words"].append(word)
    return groups


if __name__ == "__main__":
    for w in ["温柔", "非常温柔", "有点凶", "慵懒", "大声一点", "倔", "", "轻快", "坏笑", "小声"]:
        pid, p, m, mode = resolve(w)
        print(repr(w), "->", pid, m, mode, p)
