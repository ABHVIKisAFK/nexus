import os

ENV_FILE = os.path.expanduser("~/.nexus/.env")
MAIN_MODEL = "openai/gpt-oss-120b"
FAST_MODEL = "openai/gpt-oss-20b"
API_URL = "https://api.groq.com/openai/v1/chat/completions"


def get_key():
    try:
        for line in open(ENV_FILE):
            if line.startswith("GROQ_API_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""
