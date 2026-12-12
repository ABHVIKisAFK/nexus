"""Multi-provider AI router, fallback handler, streamer, and usage tracker."""
import argparse
import json
import os
import time
import urllib.request
from nexus import memory

HOME = os.path.expanduser("~")
ENV_FILE = os.path.join(HOME, ".nexus", ".env")
ACTIVE_FILE = os.path.join(HOME, ".nexus", "active_provider.json")

DEFAULT_PROVIDERS = {
    "groq": {"kind": "openai_compat", "base_url": "https://api.groq.com/openai/v1", "env_key": "GROQ_API_KEY", "model": "llama-3.3-70b-versatile", "requires_key": True},
    "gemini": {"kind": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "env_key": "GEMINI_API_KEY", "model": "gemini-2.5-flash", "requires_key": True},
    "openai": {"kind": "openai_compat", "base_url": "https://api.openai.com/v1", "env_key": "OPENAI_API_KEY", "model": "gpt-4o-mini", "requires_key": True},
    "claude": {"kind": "anthropic", "base_url": "https://api.anthropic.com/v1", "env_key": "ANTHROPIC_API_KEY", "model": "claude-3-5-haiku-latest", "requires_key": True},
    "local": {"kind": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "env_key": "LOCAL_AI_API_KEY", "model": "llama3.2:3b", "requires_key": False},
}


class RouterError(Exception):
    pass


def _load_env() -> dict[str, str]:
    env = dict(os.environ)
    if os.path.isfile(ENV_FILE):
        try:
            with open(ENV_FILE, encoding="utf-8", errors="replace") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except OSError:
            pass
    return env


def provider_configs() -> dict[str, dict]:
    env = _load_env()
    cfgs = {}
    for name, base in DEFAULT_PROVIDERS.items():
        cfg = dict(base)
        up = name.upper()
        cfg["base_url"] = (env.get(f"{up}_BASE_URL") or (env.get("LOCAL_AI_URL") if name == "local" else "") or cfg["base_url"]).rstrip("/")
        cfg["model"] = (env.get(f"{up}_MODEL") or (env.get("LOCAL_AI_MODEL") if name == "local" else "") or cfg["model"]).strip()
        key = env.get(cfg["env_key"], "").strip()
        cfg["has_key"] = bool(key)
        cfg["api_key"] = key
        cfg["configured"] = bool(key) or (not cfg["requires_key"])
        cfgs[name] = cfg
    return cfgs


def get_active_provider() -> tuple[str, list[str]]:
    cfgs = provider_configs()
    order = ["groq", "gemini", "openai", "claude", "local"]
    active = None
    if os.path.isfile(ACTIVE_FILE):
        try:
            data = json.load(open(ACTIVE_FILE, encoding="utf-8"))
            p = (data.get("active") or "").strip().lower()
            if p in cfgs:
                active = p
            custom = [x.strip().lower() for x in (data.get("fallback_order") or []) if x.strip().lower() in cfgs]
            if custom:
                order = custom + [x for x in order if x not in custom]
        except Exception:
            pass
    if not active:
        active = next((n for n in order if cfgs[n]["configured"]), "groq")
    return active, [active] + [n for n in order if n != active and cfgs[n]["configured"]]


def set_active_provider(provider_name: str, model: str | None = None, fallback_order: list[str] | None = None) -> dict:
    p = (provider_name or "").strip().lower()
    cfgs = provider_configs()
    if p not in cfgs:
        raise RouterError(f"Unknown provider '{p}'. Choose from: {', '.join(cfgs)}")
    data = {}
    if os.path.isfile(ACTIVE_FILE):
        try:
            data = json.load(open(ACTIVE_FILE, encoding="utf-8"))
        except Exception:
            data = {}
    data["active"] = p
    if fallback_order:
        data["fallback_order"] = [x.strip().lower() for x in fallback_order if x.strip().lower() in cfgs]
    os.makedirs(os.path.dirname(ACTIVE_FILE), exist_ok=True)
    json.dump(data, open(ACTIVE_FILE, "w", encoding="utf-8"), indent=2)
    if model and model.strip():
        key_name = "LOCAL_AI_MODEL" if p == "local" else f"{p.upper()}_MODEL"
        lines = open(ENV_FILE, encoding="utf-8", errors="replace").read().splitlines() if os.path.isfile(ENV_FILE) else []
        out, found = [], False
        for line in lines:
            if line.startswith(key_name + "="):
                out.append(f"{key_name}={model.strip()}")
                found = True
            else:
                out.append(line)
        if not found:
            out.append(f"{key_name}={model.strip()}")
        open(ENV_FILE, "w", encoding="utf-8").write("\n".join(out).strip() + "\n")
        os.chmod(ENV_FILE, 0o600)
    return {"active_provider": p, "model": provider_configs()[p]["model"], "fallback_chain": get_active_provider()[1]}


def _ensure_usage(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS api_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, model TEXT NOT NULL, prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL DEFAULT 0, success INTEGER NOT NULL DEFAULT 1, error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);")
    conn.commit()


def record_usage(provider: str, model: str, prompt_tokens: int = 0, completion_tokens: int = 0, total_tokens: int | None = None, latency_ms: int = 0, success: bool = True, error: str = "") -> None:
    pt, ct = max(0, int(prompt_tokens or 0)), max(0, int(completion_tokens or 0))
    tt = max(0, int(total_tokens if total_tokens is not None else pt + ct))
    try:
        conn = memory.connect()
        _ensure_usage(conn)
        conn.execute("INSERT INTO api_usage(provider, model, prompt_tokens, completion_tokens, total_tokens, latency_ms, success, error, created_at) VALUES(?,?,?,?,?,?,?,?,?)", (provider, model, pt, ct, tt, int(latency_ms), 1 if success else 0, (error or "")[:240], time.time()))
        conn.commit()
        conn.close()
    except Exception:
        pass


def usage_summary(limit_recent: int = 10) -> dict:
    conn = memory.connect()
    _ensure_usage(conn)
    by_pm = [dict(r) for r in conn.execute("SELECT provider, model, COUNT(*) AS calls, SUM(CASE WHEN success=1 THEN 1 ELSE 0 END) AS ok_calls, SUM(prompt_tokens) AS prompt_tokens, SUM(completion_tokens) AS completion_tokens, SUM(total_tokens) AS total_tokens, ROUND(AVG(latency_ms), 1) AS avg_latency_ms FROM api_usage GROUP BY provider, model ORDER BY total_tokens DESC, calls DESC").fetchall()]
    recent = [{**dict(r), "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["created_at"]))} for r in conn.execute("SELECT provider, model, prompt_tokens, completion_tokens, total_tokens, latency_ms, success, error, created_at FROM api_usage ORDER BY id DESC LIMIT ?", (max(1, min(int(limit_recent or 10), 50)),)).fetchall()]
    conn.close()
    return {"by_provider_model": by_pm, "recent_calls": recent}


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 45) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "User-Agent": "NEXUS-Router/1.0", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _text_only(messages: list[dict]) -> tuple[str, list[dict]]:
    sys_p, conv = [], []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
        txt = str(c or "")
        if m.get("role") == "system":
            sys_p.append(txt)
        elif m.get("role") == "assistant":
            conv.append({"role": "assistant", "content": txt})
        else:
            conv.append({"role": "user", "content": txt})
    return "\n\n".join(sys_p), conv or [{"role": "user", "content": ""}]


def _call_openai_compat(cfg: dict, messages: list[dict], model: str, tools: list[dict] | None, temperature: float) -> tuple[dict, dict]:
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    body = {"model": model, "messages": messages, "temperature": temperature}
    if tools:
        body["tools"], body["tool_choice"] = tools, "auto"
    res = _post_json(cfg["base_url"] + "/chat/completions", body, headers)
    msg = ((res.get("choices") or [{}])[0]).get("message") or {}
    out = {"role": msg.get("role") or "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        out["tool_calls"] = msg["tool_calls"]
    u = res.get("usage") or {}
    return out, {"prompt_tokens": u.get("prompt_tokens", 0), "completion_tokens": u.get("completion_tokens", 0), "total_tokens": u.get("total_tokens", 0)}


def _call_anthropic(cfg: dict, messages: list[dict], model: str, temperature: float) -> tuple[dict, dict]:
    if not cfg.get("api_key"):
        raise RouterError("ANTHROPIC_API_KEY is missing.")
    sys_txt, conv = _text_only(messages)
    body = {"model": model, "max_tokens": 2048, "temperature": temperature, "messages": conv}
    if sys_txt:
        body["system"] = sys_txt
    res = _post_json(cfg["base_url"] + "/messages", body, {"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"})
    txt = "".join(b.get("text", "") for b in (res.get("content") or []) if isinstance(b, dict) and b.get("type") == "text")
    u = res.get("usage") or {}
    pt, ct = u.get("input_tokens", 0), u.get("output_tokens", 0)
    return {"role": "assistant", "content": txt}, {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}


def _call_gemini(cfg: dict, messages: list[dict], model: str, temperature: float) -> tuple[dict, dict]:
    if not cfg.get("api_key"):
        raise RouterError("GEMINI_API_KEY is missing.")
    sys_txt, conv = _text_only(messages)
    contents = [{"role": ("model" if m["role"] == "assistant" else "user"), "parts": [{"text": m["content"]}]} for m in conv]
    body = {"contents": contents, "generationConfig": {"temperature": temperature}}
    if sys_txt:
        body["systemInstruction"] = {"parts": [{"text": sys_txt}]}
    res = _post_json(f"{cfg['base_url']}/models/{model}:generateContent?key={cfg['api_key']}", body, {})
    parts = ((((res.get("candidates") or [{}])[0]).get("content") or {}).get("parts")) or []
    txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p)
    um = res.get("usageMetadata") or {}
    pt, ct = um.get("promptTokenCount", 0), um.get("candidatesTokenCount", 0)
    return {"role": "assistant", "content": txt}, {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": um.get("totalTokenCount", pt + ct)}


def route_chat(messages: list[dict], provider: str | None = None, model: str | None = None, tools: list[dict] | None = None, allow_fallback: bool = True, temperature: float = 0.2) -> dict:
    cfgs = provider_configs()
    active, chain = get_active_provider()
    start_p = (provider or active).strip().lower()
    if start_p not in cfgs:
        return {"error": f"Unknown provider '{start_p}'."}
    candidates = [start_p] + ([p for p in chain if p != start_p] if allow_fallback else [])
    errors = []
    for idx, pname in enumerate(candidates):
        cfg = cfgs[pname]
        use_model = model if (idx == 0 and model) else cfg["model"]
        if cfg["requires_key"] and not cfg["has_key"]:
            err = f"{pname}: missing {cfg['env_key']}"
            errors.append(err)
            record_usage(pname, use_model, success=False, error=err)
            continue
        t0 = time.monotonic()
        try:
            if cfg["kind"] == "openai_compat":
                msg, u = _call_openai_compat(cfg, messages, use_model, tools, temperature)
            elif cfg["kind"] == "anthropic":
                msg, u = _call_anthropic(cfg, messages, use_model, temperature)
            elif cfg["kind"] == "gemini":
                msg, u = _call_gemini(cfg, messages, use_model, temperature)
            else:
                raise RouterError(f"Unsupported kind '{cfg['kind']}'.")
            dt = int((time.monotonic() - t0) * 1000)
            record_usage(pname, use_model, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), u.get("total_tokens", 0), dt, True)
            return {"ok": True, "provider": pname, "model": use_model, "fallback_used": pname != start_p, "errors_before_success": errors, "latency_ms": dt, "usage": u, "message": msg}
        except Exception as e:
            dt = int((time.monotonic() - t0) * 1000)
            err = str(e)[:200] or type(e).__name__
            errors.append(f"{pname} ({use_model}): {err}")
            record_usage(pname, use_model, latency_ms=dt, success=False, error=err)
    return {"ok": False, "error": "All candidate providers failed.", "attempts": errors}


def stream_text(prompt: str, provider: str | None = None, model: str | None = None, chunk_chars: int = 48):
    res = route_chat([{"role": "user", "content": prompt}], provider=provider, model=model, allow_fallback=True)
    if not res.get("ok"):
        raise RouterError(res.get("error") or "Routing failed.")
    text = (res.get("message") or {}).get("content") or ""
    step = max(8, int(chunk_chars or 48))
    for i in range(0, len(text), step):
        yield text[i : i + step]


def _schema(name: str, desc: str, props: dict, req: tuple = ()) -> dict:
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": list(req)}}}


SCHEMAS = [
    _schema("switch_provider", "Switch active AI provider (groq, gemini, openai, claude, local) and optional model.", {"provider": {"type": "string", "enum": list(DEFAULT_PROVIDERS.keys())}, "model": {"type": "string"}, "fallback_order": {"type": "array", "items": {"type": "string"}}}, ("provider",)),
    _schema("provider_status", "Show configured AI providers (no API keys), fallback chain, and SQLite usage stats.", {"limit_recent": {"type": "integer"}}),
]
TOOLS = {
    "switch_provider": lambda a: set_active_provider(a.get("provider") or "", a.get("model"), a.get("fallback_order")),
    "provider_status": lambda a: {"active_provider": get_active_provider()[0], "fallback_chain": get_active_provider()[1], "providers": {k: {"model": v["model"], "base_url": v["base_url"], "configured": v["configured"], "has_key": v["has_key"]} for k, v in provider_configs().items()}, "usage": usage_summary(int(a.get("limit_recent") or 8))},
}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.router")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sw = sub.add_parser("use"); sw.add_argument("provider", choices=list(DEFAULT_PROVIDERS.keys())); sw.add_argument("--model", default=None)
    u = sub.add_parser("usage"); u.add_argument("--limit", type=int, default=10)
    ak = sub.add_parser("ask"); ak.add_argument("prompt"); ak.add_argument("--provider", default=None); ak.add_argument("--model", default=None)
    a = p.parse_args()
    if a.cmd == "status":
        print(json.dumps(TOOLS["provider_status"]({}), indent=2))
    elif a.cmd == "use":
        print(json.dumps(set_active_provider(a.provider, a.model), indent=2))
    elif a.cmd == "usage":
        print(json.dumps(usage_summary(a.limit), indent=2))
    elif a.cmd == "ask":
        print(json.dumps(route_chat([{"role": "user", "content": a.prompt}], provider=a.provider, model=a.model), indent=2))


if __name__ == "__main__":
    main()
