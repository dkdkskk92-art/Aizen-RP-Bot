import json
import logging
import os
import time
import subprocess
import atexit
import urllib.request
import urllib.error
from collections import defaultdict, deque

TOKEN = os.environ["BOT_TOKEN"]
OLLAMA = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.getenv("OLLAMA_MODEL", "qwen3:0.6b")
SYSTEM = os.getenv("SYSTEM_PROMPT", "Ты Айзен, дружелюбный помощник в Telegram. Отвечай на языке пользователя, понятно и по делу.")
history = defaultdict(lambda: deque(maxlen=12))
logging.basicConfig(level=logging.INFO)

def post(url, data, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)

def telegram(method, data):
    return post(f"https://api.telegram.org/bot{TOKEN}/{method}", data, 70)

def send(chat, text, reply=None):
    data = {"chat_id": chat, "text": text[:4000]}
    if reply:
        data["reply_parameters"] = {"message_id": reply, "allow_sending_without_reply": True}
    telegram("sendMessage", data)

def handle(msg, bot):
    text = msg.get("text", "").strip()
    if not text or msg.get("from", {}).get("is_bot"):
        return
    chat = msg["chat"]["id"]
    user = msg["from"]["id"]
    mid = msg["message_id"]
    key = (chat, user)
    command, _, rest = text.partition(" ")
    cmd = command.split("@")[0].lower()
    if cmd == "/start" or cmd == "/help":
        send(chat, "Привет! Я Айзен. Напиши мне в личку или используй /ask вопрос в группе. /reset — сбросить историю.", mid)
        return
    if cmd == "/reset":
        history.pop(key, None)
        send(chat, "История диалога сброшена.", mid)
        return
    if cmd == "/ask":
        text = rest.strip()
    elif text.startswith("/"):
        return
    elif msg["chat"]["type"] != "private":
        mention = "@" + bot["username"]
        reply = msg.get("reply_to_message", {}).get("from", {}).get("id") == bot["id"]
        if mention.lower() not in text.lower() and not reply:
            return
        import re
        text = re.sub(re.escape(mention), "", text, flags=re.I).strip()
    if not text:
        send(chat, "Напиши вопрос после команды /ask.", mid)
        return
    messages = [{"role": "system", "content": SYSTEM}, *history[key], {"role": "user", "content": text[:4000]}]
    try:
        result = post(OLLAMA + "/api/chat", {"model": MODEL, "messages": messages, "stream": False, "think": False, "options": {"num_ctx": 2048}}, 240)
        answer = result["message"]["content"].strip()
        if not answer:
            raise ValueError("Empty model response")
        history[key].append(messages[-1])
        history[key].append({"role": "assistant", "content": answer})
        send(chat, answer, mid)
    except Exception as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        logging.warning("AI request failed: %s: %s", type(exc).__name__, reason)
        send(chat, "Не удалось получить ответ от ИИ. Попробуй позже.", mid)

def main():
    bot = telegram("getMe", {})["result"]
    offset = 0
    while True:
        try:
            updates = telegram("getUpdates", {"offset": offset, "timeout": 50, "allowed_updates": ["message"]})["result"]
            for update in updates:
                offset = update["update_id"] + 1
                if "message" in update:
                    try:
                        handle(update["message"], bot)
                    except Exception as exc:
                        logging.warning("Message handling failed: %s", type(exc).__name__)
        except Exception as exc:
            logging.warning("Polling failed: %s", type(exc).__name__)
            time.sleep(5)

def start_ollama():
    os.makedirs(os.getenv("OLLAMA_MODELS", "/app/data/ollama"), exist_ok=True)
    proc = subprocess.Popen(["ollama", "serve"])
    def stop():
        if proc.poll() is None:
            proc.terminate()
    atexit.register(stop)
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError("Ollama exited during startup")
        try:
            with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=2):
                break
        except (urllib.error.URLError, TimeoutError):
            time.sleep(1)
    else:
        raise RuntimeError("Ollama startup timed out")
    logging.info("Checking model %s", MODEL)
    subprocess.run(["ollama", "pull", MODEL], check=True)

if __name__ == "__main__":
    start_ollama()
    main()
