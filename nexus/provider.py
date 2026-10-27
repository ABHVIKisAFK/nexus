import json
import re
import time
import urllib.error
import urllib.request

from nexus import config


class ProviderError(Exception):
    pass


def _wait_from(detail):
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", detail)
    if not m:
        return 5.0
    secs = int(m.group(1) or 0) * 60 + float(m.group(2)) / (
        1000 if m.group(3) == "ms" else 1)
    return min(secs + 1, 30)


def chat(messages, model=None, tools=None, retries=3):
    key = config.get_key()
    if not key:
        raise ProviderError("No API key found in ~/.nexus/.env")
    model = model or config.MAIN_MODEL
    for attempt in range(retries + 1):
        body = {"model": model, "messages": messages}
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(
            config.API_URL,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "User-Agent": "nexus/0.1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            if e.code == 429 and attempt < retries:
                wait = _wait_from(detail)
                if attempt >= 1 and model == config.MAIN_MODEL:
                    model = config.FAST_MODEL
                    print("  [rate limit: switching to the smaller model]")
                print(f"  [rate limit: waiting {wait:.0f}s]")
                time.sleep(wait)
                continue
            raise ProviderError(f"HTTP {e.code}: {detail[:250]}")
        except Exception as e:
            if attempt < retries:
                time.sleep(2)
                continue
            raise ProviderError(str(e))
