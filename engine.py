# -*- coding: utf-8 -*-
"""爱莉希雅语音引擎：管 GSV 服务、逐句合成、拼接、留档。

不联网、不调用任何云端接口。9880 没起来就自己拉起一个。
"""
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from array import array
from datetime import datetime

import tones
import textproc as tp

ROOT = os.path.dirname(os.path.abspath(__file__))
API_HOST = "127.0.0.1"
API_PORT = 9880
API = "http://%s:%d" % (API_HOST, API_PORT)
KEPT = os.path.join(ROOT, "保留")      # 点了「保存」才进这里
TAKES = os.path.join(ROOT, "临时")     # 每次合成都丢这里，关程序自动清空
HISTORY = KEPT                          # 兼容旧名字
CONFIG_PATH = os.path.join(ROOT, "config.json")
CONFIG_EXAMPLE = os.path.join(ROOT, "config.example.json")
SERVER_LOG = os.path.join(ROOT, "gsv-server.log")

# 机器相关的路径默认留空：必须自己填 config.json（照 config.example.json 抄一份）
DEFAULT_CONFIG = {
    "gsv_dir": "",
    "python_exe": "",          # 空 = 用 <gsv_dir>\runtime\python.exe
    "gsv_temp": "",            # 空 = 用 <app>\.gsv-temp
    "gpt_weights": "",
    "sovits_weights": "",
    "ref_audio": "",
    "prompt_text": "",
    "text_lang": "zh",
    "prompt_lang": "zh",
    "top_k": 15,
    "top_p": 1.0,
    "temperature": 1.0,
    "speed": 1.0,
    "gain_db": 0.0,
    "fragment_interval": 0.30,
    "repetition_penalty": 1.35,
    "stop_server_on_exit": True,
}

_loaded = {"gpt": None, "sovits": None}
_lock_ready = threading.Lock()
_server_proc = None
_last_config_error = None


def _expand(p):
    return os.path.abspath(os.path.expandvars(os.path.expanduser(p))) if p else ""


def gsv_dir(cfg=None):
    cfg = cfg or load_config()
    return _expand(cfg.get("gsv_dir") or "")


def runtime_py(cfg=None):
    cfg = cfg or load_config()
    p = cfg.get("python_exe")
    if p:
        return _expand(p)
    d = gsv_dir(cfg)
    return os.path.join(d, "runtime", "python.exe") if d else ""


def gsv_temp(cfg=None):
    cfg = cfg or load_config()
    p = cfg.get("gsv_temp")
    return _expand(p) if p else os.path.join(ROOT, ".gsv-temp")


def check_paths(cfg=None):
    """返回「还没配好」的清单，空列表表示能开工了。"""
    cfg = cfg or load_config()
    miss = []
    if not cfg.get("gsv_dir"):
        miss.append("gsv_dir：没填（指向 GPT-SoVITS v2Pro 根目录，里面有 api_v2.py）")
    for key, label in (("gpt_weights", "GPT 权重"), ("sovits_weights", "SoVITS 权重"),
                       ("ref_audio", "参考音频")):
        p = _expand(cfg.get(key) or "")
        if not p:
            miss.append("%s：没填" % label)
        elif not os.path.exists(p):
            miss.append("%s：%s（文件不存在）" % (label, p))
    d = gsv_dir(cfg)
    if d and not os.path.exists(os.path.join(d, "api_v2.py")):
        miss.append("GSV 目录：%s（没有 api_v2.py）" % d)
    py = runtime_py(cfg)
    if py and not os.path.exists(py):
        miss.append("GSV 的 python：%s（不存在）" % py)
    return miss


def get_config_error():
    """返回最近一次 load_config() 遇到的错误说明，无错返回 None。"""
    return _last_config_error


def load_config():
    global _last_config_error
    _last_config_error = None
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                _last_config_error = "config.json 顶层必须是 JSON 对象（{...}），已暂用默认配置。"
            else:
                cfg.update(data)
        except json.JSONDecodeError as e:
            _last_config_error = (
                "config.json 第 %d 行第 %d 列格式有误：%s\n"
                "常见原因：行尾多了逗号，或 Windows 路径的反斜杠没写成双斜杠（\\\\）。"
            ) % (e.lineno, e.colno, e.msg)
        except OSError as e:
            _last_config_error = "无法读取 config.json：%s" % e
    return cfg


def save_config(cfg):
    global _last_config_error
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    _last_config_error = None


# ---------------------------------------------------------------- server

def port_open(timeout=0.4):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((API_HOST, API_PORT)) == 0


def _tail_server_log(max_lines=18):
    if not os.path.exists(SERVER_LOG):
        return ""
    try:
        with open(SERVER_LOG, "r", encoding="utf-8", errors="replace") as f:
            lines = [ln.rstrip() for ln in f.readlines() if ln.strip()]
        return "\n".join(lines[-max_lines:])
    except Exception:
        return ""


def server_owned():
    """当前是否有由本程序拉起且仍在运行的 GSV 子进程。"""
    return _server_proc is not None and _server_proc.poll() is None


def ensure_server(log, cfg=None):
    global _server_proc
    cfg = cfg or load_config()
    if port_open():
        log("GSV 服务已在 9880 上跑着")
        return True

    miss = [m for m in check_paths(cfg) if "GSV" in m or "python" in m]
    if miss:
        raise RuntimeError("GSV 没配好：\n" + "\n".join("· " + m for m in miss)
                           + "\n\n改 config.json 里的 gsv_dir / python_exe。")

    log("9880 没开，正在拉起 GSV（第一次冷启动要几十秒）…")
    tmp = gsv_temp(cfg)
    os.makedirs(tmp, exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = tmp
    env["TMP"] = tmp
    env["GSV_EXIT_WITH_DSH"] = "0"

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
    try:
        with open(SERVER_LOG, "a", encoding="utf-8", errors="replace") as logf:
            logf.write("\n===== %s start =====\n" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            logf.flush()
            proc = subprocess.Popen(
                [runtime_py(cfg), "-s", "api_v2.py", "-a", API_HOST, "-p", str(API_PORT)],
                cwd=gsv_dir(cfg), env=env, stdout=logf, stderr=logf,
                creationflags=creationflags,
            )
        _server_proc = proc
    except Exception as e:
        log("拉不起来：%s" % e)
        return False

    t0 = time.time()
    while time.time() - t0 < 300:
        if port_open():
            time.sleep(1.5)
            log("GSV 起来了（%.0f 秒）" % (time.time() - t0))
            return True
        rc = proc.poll()
        if rc is not None:
            _server_proc = None
            tail = _tail_server_log()
            log("GSV 启动后异常退出（退出码 %s），详见 gsv-server.log" % rc)
            msg = "GSV 启动后异常退出（退出码 %s）" % rc
            if tail:
                msg += "\n\n最近日志：\n" + tail
            raise RuntimeError(msg)
        time.sleep(1.0)
    log("等了 5 分钟 9880 还没监听，看 gsv-server.log")
    return False


def stop_server(log=None, only_owned=True):
    """停止 GSV 服务。only_owned=True 时仅关闭由本程序拉起的实例。"""
    global _server_proc
    proc = _server_proc
    if only_owned and proc is None:
        return False

    if port_open(0.3):
        try:
            urllib.request.urlopen(API + "/control?command=exit", timeout=2).read()
            if log:
                log("已向 GSV 发送退出指令")
        except Exception:
            pass

    if proc is not None:
        try:
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        _server_proc = None

    _loaded["gpt"] = _loaded["sovits"] = None
    return True


def _get(path, **query):
    url = API + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    with urllib.request.urlopen(url, timeout=300) as r:
        return r.read().decode("utf-8", "replace")


def _post(path, payload, timeout=600):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        API + path, data=data, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise RuntimeError("GSV 返回 %s：%s ｜ 文本=%r" % (e.code, body, payload.get("text")))


def load_weights(cfg, log, force=False):
    gpt, sovits = cfg["gpt_weights"], cfg["sovits_weights"]
    if not force and _loaded["gpt"] == gpt and _loaded["sovits"] == sovits:
        return True
    if _loaded["gpt"] != gpt or force:
        log("载入 GPT 权重：%s" % os.path.basename(gpt))
        _get("/set_gpt_weights", weights_path=gpt)
        _loaded["gpt"] = gpt
    if _loaded["sovits"] != sovits or force:
        log("载入 SoVITS 权重：%s" % os.path.basename(sovits))
        _get("/set_sovits_weights", weights_path=sovits)
        _loaded["sovits"] = sovits
    return True


def ensure_ready(cfg, log):
    with _lock_ready:
        miss = check_paths(cfg)
        if miss:
            raise RuntimeError("配置还没填好：\n" + "\n".join("· " + m for m in miss)
                               + "\n\n请改 config.json（照 config.example.json 抄一份），"
                                 "或在「设置」页里填路径。")
        if not ensure_server(log, cfg):
            raise RuntimeError("GSV 服务没起来")
        load_weights(cfg, log)
        return True


def _build_tts_payload(text, p, cfg, temp_bias=0.0):
    """统一拼装发往 GPT-SoVITS /tts 的请求体。"""
    temp = round(max(0.5, min(1.4, float(p["temp"]) + float(temp_bias))), 3)
    return {
        "text": text,
        "text_lang": cfg["text_lang"],
        "ref_audio_path": cfg["ref_audio"],
        "prompt_text": cfg["prompt_text"],
        "prompt_lang": cfg["prompt_lang"],
        "top_k": int(p["top_k"]),
        "top_p": float(p["top_p"]),
        "temperature": temp,
        "text_split_method": "cut5",
        "batch_size": 1,
        "speed_factor": float(p["speed"]),
        "fragment_interval": float(cfg["fragment_interval"]),
        "seed": -1,
        "parallel_infer": True,
        "repetition_penalty": float(cfg["repetition_penalty"]),
        "media_type": "wav",
    }


def _chunk_cache_key(text, p, cfg):
    """按文本、模型/参考音频路径与核心采样参数计算缓存指纹，防止调参或换模型误复用旧片。"""
    sig = {
        "text": text,
        "gpt_weights": _expand(cfg.get("gpt_weights") or ""),
        "sovits_weights": _expand(cfg.get("sovits_weights") or ""),
        "ref_audio": _expand(cfg.get("ref_audio") or ""),
        "prompt_text": cfg.get("prompt_text") or "",
        "text_lang": cfg.get("text_lang", "zh"),
        "prompt_lang": cfg.get("prompt_lang", "zh"),
        "fragment_interval": round(float(cfg.get("fragment_interval", 0.30)), 4),
        "repetition_penalty": round(float(cfg.get("repetition_penalty", 1.35)), 4),
        "top_k": int(p["top_k"]),
        "top_p": round(float(p["top_p"]), 4),
        "temp": round(float(p["temp"]), 4),
        "speed": round(float(p["speed"]), 4),
    }
    raw = json.dumps(sig, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


# ---------------------------------------------------------------- text

BRACKET_RE = tp.BRACKET_RE
SPLIT_RE = tp.SPLIT_RE
split_sentences = tp.split_sentences
_has_word = tp._has_word


def _params_for(word, k=1.0):
    """把一个语气词（或积木）变成参数组。"""
    pid, p, matched, mode = tones.resolve(word)
    if pid and abs(k - 1.0) > 0.001:
        p = tones.params_from(pid, k)
    return pid, p, matched, mode


def parse_sentence(sent, global_speed, global_pause, global_gain, forced=None):
    """forced: {"word": "温柔", "k": 1.0} —— 界面拖上来的积木优先于句子里的括号。"""
    brackets = BRACKET_RE.findall(sent)
    spoken = BRACKET_RE.sub("", sent).strip()
    tones_list = []
    unknown = []

    if forced:
        pid, p, matched, mode = _params_for(forced.get("word", ""), float(forced.get("k", 1.0)))
        if pid:
            p = dict(p)
            k = float(forced.get("k", 1.0))
            if abs(k - 1.0) > 0.01:
                p["label"] = "%s·%s" % (p["label"].split("×")[0],
                                        {0.65: "轻", 1.4: "强"}.get(round(k, 2), "×%s" % k))
            p.update({"raw": forced.get("word", ""), "matched": matched,
                      "mode": mode, "pid": pid})
            tones_list.append(p)
        else:
            unknown.append(forced.get("word", ""))

    # 拖了积木就以积木为准：句子里的（括号）只从文本里去掉，不再参与
    for b in ([] if forced else brackets):
        pid, p, matched, mode = _params_for(b)
        if mode == "none":
            unknown.append(b)
            continue
        p = dict(p)
        p["raw"] = b
        p["matched"] = matched
        p["mode"] = mode
        p["pid"] = pid
        tones_list.append(p)

    if not tones_list:
        p = tones.neutral_params()
        p.update({"raw": "", "matched": "", "mode": "none", "pid": None})
    elif len(tones_list) == 1:
        p = tones_list[0]
    else:
        # 多个括号：参数取平均，停顿取最大
        p = {"raw": " / ".join(t["raw"] for t in tones_list),
             "matched": " / ".join(t["matched"] for t in tones_list),
             "mode": "multi", "pid": ",".join(str(t["pid"]) for t in tones_list)}
        for key in ("speed", "temp", "top_k", "top_p", "gain"):
            p[key] = sum(t[key] for t in tones_list) / len(tones_list)
        p["pause"] = max(t["pause"] for t in tones_list)
        p["label"] = " + ".join(t["label"] for t in tones_list)

    p["speed"] = round(p["speed"] * global_speed, 3)
    p["pause"] = round(p["pause"] * global_pause, 2)
    p["gain"] = round(p["gain"] + global_gain, 2)
    p["text"] = spoken
    p["unknown"] = unknown
    return p


# ---------------------------------------------------------------- audio

def _wav_parts(raw):
    with wave.open(io.BytesIO(raw), "rb") as w:
        return (w.getnchannels(), w.getsampwidth(), w.getframerate()), w.readframes(w.getnframes())


def _apply_gain(frames, gain_db):
    if abs(gain_db) < 0.05:
        return frames
    factor = 10 ** (gain_db / 20.0)
    a = array("h")
    a.frombytes(frames)
    peak_before = max(abs(min(a)), abs(max(a))) if len(a) else 0
    for i in range(len(a)):
        v = int(a[i] * factor)
        a[i] = 32767 if v > 32767 else (-32768 if v < -32768 else v)
    return a.tobytes(), peak_before


def _silence(nframes, params):
    return b"\x00" * (nframes * params[0] * params[1])


def concat(parts, out_path):
    """parts: [(params, frames)]"""
    params = parts[0][0]
    for p, _ in parts:
        if p != params:
            raise RuntimeError("采样参数不一致：%s vs %s" % (params, p))
    with wave.open(out_path, "wb") as w:
        w.setnchannels(params[0])
        w.setsampwidth(params[1])
        w.setframerate(params[2])
        for _, frames in parts:
            w.writeframes(frames)
    return params


def synthesize(script, opts, log, overrides=None):
    """返回 {path, duration, samples:[...], cfg}

    overrides: {句子下标(0起): {"word": "温柔", "k": 1.0}}，来自界面拖上去的积木。
    """
    cfg = load_config()
    ensure_ready(cfg, log)
    overrides = overrides or {}

    g_speed = float(opts.get("speed", 1.0))
    g_pause = float(opts.get("pause_scale", 1.0))
    g_gain = float(opts.get("gain_db", 0.0))
    temp_bias = float(opts.get("temp_bias", 0.0))

    sents = split_sentences(script)
    if not sents:
        raise RuntimeError("没有可合成的文本")

    log("共 %d 句，开始逐句合成" % len(sents))
    pieces = []
    meta = []
    first_params = None
    for i, s in enumerate(sents, 1):
        p = parse_sentence(s, g_speed, g_pause, g_gain, forced=overrides.get(i - 1))
        if not p["text"]:
            continue
        payload = _build_tts_payload(p["text"], p, cfg, temp_bias=temp_bias)
        t0 = time.time()
        raw = _post("/tts", payload)
        dur = time.time() - t0
        (params, frames) = _wav_parts(raw)
        gained = _apply_gain(frames, p["gain"])
        if isinstance(gained, tuple):
            frames, peak = gained
            if peak * (10 ** (p["gain"] / 20.0)) > 32000:
                log("第 %d 句音量顶到削波了，建议把全局音量调低" % i)
        if first_params is None:
            first_params = params
        pieces.append((params, frames))
        if i < len(sents):
            # 停顿：用本条输出的采样率
            pause_frames = int(params[2] * p["pause"])
            pieces.append((params, _silence(pause_frames, params)))
        meta.append({
            "text": p["text"], "tone": p["label"], "mode": p["mode"],
            "matched": p["matched"], "raw": p["raw"], "unknown": p["unknown"],
            "speed": p["speed"], "temp": p["temp"], "gain": p["gain"],
            "pause": p["pause"], "seconds": round(dur, 2),
        })
        log("第 %d/%d 句好了：%s ［%s］ %.1f 秒" % (i, len(sents), p["text"][:16], p["label"], dur))

    if not pieces:
        raise RuntimeError("没合成出任何音频")

    os.makedirs(TAKES, exist_ok=True)
    slug = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]+", "", "".join(sents))[:14] or "line"
    stamp = datetime.now().strftime("%H%M%S")
    path = os.path.join(TAKES, "%s_%s.wav" % (stamp, slug))
    params = concat(pieces, path)

    with wave.open(path, "rb") as w:
        total = w.getnframes() / float(w.getframerate())

    side = {
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "text": script,
        "options": opts,
        "cfg": {k: cfg[k] for k in ("gpt_weights", "sovits_weights", "ref_audio", "prompt_text")},
        "sentences": meta,
        "duration": round(total, 2),
        "sample_rate": params[2],
    }
    with open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8") as f:
        json.dump(side, f, ensure_ascii=False, indent=2)

    log("拼好了：%.1f 秒（临时，还没保存）" % total)
    return {"path": path, "rel": os.path.relpath(path, ROOT).replace("\\", "/"),
            "duration": round(total, 2), "sentences": meta,
            "sample_rate": params[2], "saved": None}


# ---------------------------------------------------------------- 长文本任务

JOBS = os.path.join(TAKES, "job")
PARA_DIR = os.path.join(TAKES, "段落")


class Stopped(Exception):
    pass


def _safe_name(s):
    s = re.sub(r"[\\/:*?\"<>|]", "_", s or "").strip()
    return s[:40] or "段落"


def run_plan(plan, opts, log, progress=None, should_stop=None, should_pause=None):
    """按计划分片合成。同参数已完成的片直接复用（断点续跑 / 改音量停顿秒重拼）。

    progress(dict) 会被高频调用：done/total/para/eta/label
    should_stop() 返回 True 就停下，已完成的片保留。
    should_pause() 返回 True 时在片间暂停等待恢复。
    """
    cfg = load_config()
    ensure_ready(cfg, log)
    work = os.path.join(JOBS, plan["hash"])
    os.makedirs(work, exist_ok=True)
    os.makedirs(PARA_DIR, exist_ok=True)

    total = max(1, plan["chunks"])
    done = 0
    t0 = time.time()
    out_paras = []
    reused = 0

    for para in plan["paragraphs"]:
        chunk_paths = []
        for ch in para["chunks"]:
            while should_pause and should_pause():
                if should_stop and should_stop():
                    raise Stopped("已取消")
                time.sleep(0.15)
            if should_stop and should_stop():
                raise Stopped("已取消")

            p = tp.spec_params(ch["spec"], opts)
            ckey = _chunk_cache_key(ch["text"], p, cfg)
            path = os.path.join(work, "p%03d_c%03d_%s.wav" % (para["index"], ch["index"], ckey))
            chunk_paths.append((path, p))

            if os.path.exists(path) and os.path.getsize(path) > 2000:
                reused += 1
            else:
                payload = _build_tts_payload(ch["text"], p, cfg)
                try:
                    raw = _post("/tts", payload)
                except Exception as e:
                    log("第 %d 片失败，重试一次：%s" % (ch["index"] + 1, e))
                    raw = _post("/tts", payload)
                with open(path, "wb") as f:
                    f.write(raw)

            done += 1
            if progress:
                el = time.time() - t0
                eta = (el / done) * (total - done) if done else 0
                progress({
                    "done": done, "total": total,
                    "para": para["title"], "para_no": para["index"] + 1,
                    "chunk": ch["index"] + 1, "chunks": len(para["chunks"]),
                    "label": ch["label"], "elapsed": round(el, 1),
                    "eta": round(eta, 1),
                })

        # 段落拼接：片与片之间补停顿，音量与停顿在此阶段动态生效
        merged = []
        for ci, (path, p) in enumerate(chunk_paths):
            with open(path, "rb") as f:
                raw_wav = f.read()
            (params, frames) = _wav_parts(raw_wav)
            g = _apply_gain(frames, p["gain"])
            if isinstance(g, tuple):
                frames = g[0]
            merged.append((params, frames))
            if ci < len(chunk_paths) - 1:
                merged.append((params, _silence(int(params[2] * p["pause"]), params)))

        fname = "%03d_%s.wav" % (para["index"] + 1, _safe_name(para["title"]))
        out = os.path.join(PARA_DIR, fname)
        params = concat(merged, out)
        with wave.open(out, "rb") as w:
            dur = w.getnframes() / float(w.getframerate())

        tones_of = sorted({(c["spec"] or {}).get("label") or "中性" for c in para["chunks"]})
        out_paras.append({
            "index": para["index"], "title": para["title"], "path": out,
            "name": fname, "duration": round(dur, 2),
            "sentences": len(para["sentences"]), "chunks": len(para["chunks"]),
            "tones": tones_of, "text": "".join(s["text"] for s in para["sentences"]),
            "reused": reused,
        })
        log("第 %d 段完成：%s（%.1f 秒）" % (para["index"] + 1, para["title"], dur))
        if progress:
            progress({"para_done": True, "para_index": para["index"],
                      "title": para["title"], "duration": round(dur, 2),
                      "name": fname, "done": done, "total": total})

    total_secs = sum(p["duration"] for p in out_paras)
    summary = {
        "paragraphs": out_paras,
        "hash": plan["hash"],
        "total_seconds": round(total_secs, 2),
        "wall_seconds": round(time.time() - t0, 1),
        "reused_chunks": reused,
        "sentences": plan["sentences"],
    }
    log("全部完成：%d 段 / %.1f 秒音频 / 用时 %.0f 秒%s" % (
        len(out_paras), total_secs, time.time() - t0,
        "（复用 %d 片）" % reused if reused else ""))
    return summary


def merge_paragraphs(paras, out_path):
    pieces = []
    for p in paras:
        with open(p["path"], "rb") as f:
            (params, frames) = _wav_parts(f.read())
        pieces.append((params, frames))
        pieces.append((params, _silence(int(params[2] * 0.6), params)))
    return concat(pieces[:-1] if pieces else [], out_path)


# ---------------------------------------------------------------- 临时 / 保留

def clear_takes(keep=()):
    """清空临时区（含 job / 段落 子目录）。keep=() 全删（关程序或手动清缓存时用）。"""
    if not os.path.isdir(TAKES):
        return 0
    keep = {os.path.abspath(k) for k in keep}
    n = 0
    for root, dirs, files in os.walk(TAKES, topdown=False):
        for fn in files:
            p = os.path.abspath(os.path.join(root, fn))
            if p in keep:
                continue
            try:
                os.remove(p)
                n += 1
            except Exception:
                pass
        if os.path.abspath(root) != os.path.abspath(TAKES):
            try:
                os.rmdir(root)
            except Exception:
                pass
    return n


def clear_para_outputs():
    """仅清理段落拼接输出，保留 job 分片缓存以支持断点续跑与局部调参复用。"""
    if not os.path.isdir(PARA_DIR):
        return 0
    n = 0
    for fn in os.listdir(PARA_DIR):
        p = os.path.join(PARA_DIR, fn)
        if os.path.isfile(p):
            try:
                os.remove(p)
                n += 1
            except Exception:
                pass
    return n


def take_count():
    if not os.path.isdir(TAKES):
        return 0
    return len([f for f in os.listdir(TAKES) if f.lower().endswith(".wav")])


def save_kept(result):
    """把当前这条试听保存到「保留」文件夹，返回新路径。"""
    import shutil
    day = datetime.now().strftime("%Y-%m-%d")
    outdir = os.path.join(KEPT, day)
    os.makedirs(outdir, exist_ok=True)
    src = result["path"]
    base = os.path.basename(src)
    dst = os.path.join(outdir, base)
    n = 2
    while os.path.exists(dst):
        stem, ext = os.path.splitext(base)
        dst = os.path.join(outdir, "%s(%d)%s" % (stem, n, ext))
        n += 1
    shutil.copyfile(src, dst)
    sj = os.path.splitext(src)[0] + ".json"
    if os.path.exists(sj):
        with open(sj, "r", encoding="utf-8") as f:
            side = json.load(f)
        side["saved"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(os.path.splitext(dst)[0] + ".json", "w", encoding="utf-8") as f:
            json.dump(side, f, ensure_ascii=False, indent=2)
    return dst


# ---------------------------------------------------------------- 保留列表

def list_saved():
    """保留区的所有音频。目录是 保留\\日期\\分组\\*.wav，所以要递归。"""
    items = []
    if not os.path.isdir(KEPT):
        return items
    for root, dirs, files in os.walk(KEPT):
        rel = os.path.relpath(root, KEPT)
        parts = [] if rel == "." else rel.split(os.sep)
        day = parts[0] if parts else ""
        group = parts[1] if len(parts) > 1 else ""
        for fn in files:
            if not fn.lower().endswith(".wav"):
                continue
            p = os.path.join(root, fn)
            info = {"rel": os.path.relpath(p, ROOT).replace("\\", "/"), "name": fn,
                    "day": day, "group": group, "path": p}
            j = os.path.splitext(p)[0] + ".json"
            if os.path.exists(j):
                try:
                    with open(j, "r", encoding="utf-8") as f:
                        side = json.load(f)
                    info["text"] = side.get("text", "")
                    info["duration"] = side.get("duration", 0)
                    tones_ = side.get("sentences") or side.get("tones") or []
                    if tones_ and isinstance(tones_[0], dict):
                        info["tones"] = sorted({s.get("tone", "") for s in tones_} - {""})
                    else:
                        info["tones"] = sorted(set(tones_))
                except Exception:
                    pass
            if "duration" not in info:
                try:
                    with wave.open(p, "rb") as w:
                        info["duration"] = round(w.getnframes() / float(w.getframerate()), 2)
                except Exception:
                    info["duration"] = 0
            try:
                info["mtime"] = os.path.getmtime(p)
            except Exception:
                info["mtime"] = 0
            items.append(info)
    items.sort(key=lambda x: x.get("mtime", 0), reverse=True)
    return items[:500]


list_history = list_saved
