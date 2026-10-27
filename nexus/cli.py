import json
import platform
import subprocess

from nexus import __version__, config, provider, tools

MAX_STEPS = 6
SYSTEM = (
    "You are NEXUS, a personal assistant running in Termux on the user's "
    "Android phone. The user is a beginner. Be concise and honest. "
    "Use the tools to search the phone's file index. Only state facts that "
    "come from tool results, and never claim to have done something a tool "
    "did not confirm. The index covers only DCIM, Movies, Downloads, "
    "Documents, Pictures and Music, not the whole phone; mention this when "
    "it matters. Durations come from real video metadata. "
    "Rules: if a tool returns an error or ok=false, say so plainly "
    "and never claim success. Never say you opened a file unless "
    "open_file returned ok=true. For counts and totals use "
    "count_files and document_text_coverage, never add up listed "
    "rows. Results are capped, so check total_matches."
)


def android_version():
    try:
        out = subprocess.run(
            ["getprop", "ro.build.version.release"],
            capture_output=True, text=True, timeout=5,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def status():
    print(f"NEXUS version : {__version__}")
    print(f"Python        : {platform.python_version()}")
    print(f"Android       : {android_version()}")
    print(f"AI provider   : Groq ({config.MAIN_MODEL})")
    print(f"API key       : {'found' if config.get_key() else 'MISSING'}")
    print(f"Tools         : {', '.join(tools.TOOLS)}")


def trim(history):
    while len(history) > 25:
        del history[1]
        while len(history) > 1 and history[1]["role"] != "user":
            del history[1]


def run_agent(history):
    seen = set()
    for _ in range(MAX_STEPS):
        msg = provider.chat(history, tools=tools.SCHEMAS)
        calls = msg.get("tool_calls")
        if not calls:
            answer = msg.get("content") or ""
            history.append({"role": "assistant", "content": answer})
            return answer
        history.append({"role": "assistant",
                        "content": msg.get("content") or "",
                        "tool_calls": calls})
        for c in calls:
            name = c["function"]["name"]
            raw = c["function"].get("arguments") or "{}"
            if (name, raw) in seen:
                result = {"error": "Duplicate call skipped. Use the "
                                   "earlier result."}
            else:
                seen.add((name, raw))
                print(f"  [tool] {name} {raw}")
                result = tools.run(name, raw)
            history.append({"role": "tool", "tool_call_id": c["id"],
                            "content": json.dumps(result)[:3500]})
    answer = "I stopped after too many steps. Please ask again more simply."
    history.append({"role": "assistant", "content": answer})
    return answer


def main():
    print(f"NEXUS {__version__} - type 'help' for commands.")
    history = [{"role": "system", "content": SYSTEM}]
    while True:
        try:
            text = input("nexus> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            break
        if text in ("exit", "quit"):
            print("Bye.")
            break
        elif text == "help":
            print("help   - show this list")
            print("status - show system info")
            print("reset  - start a new conversation")
            print("exit   - leave NEXUS")
            print("Anything else is sent to the AI, which can use tools.")
        elif text == "status":
            status()
        elif text == "reset":
            history = history[:1]
            print("Conversation cleared.")
        elif text:
            mark = len(history)
            history.append({"role": "user", "content": text})
            try:
                print(run_agent(history))
            except provider.ProviderError as e:
                del history[mark:]
                print("Error:", e)
                continue
            trim(history)


if __name__ == "__main__":
    main()
