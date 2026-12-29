"""Start a local DevPilot session without saving the key to disk."""
import getpass
import os
import runpy
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path

URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"

def verify_access(key):
    """Check authentication without generating a completion or sending source."""
    req = Request("https://api.deepseek.com/models", headers={"Authorization":"Bearer "+key})
    try:
        with urlopen(req, timeout=8) as response:
            data = json.load(response)
        if not isinstance(data.get("data"), list):
            raise ValueError()
    except HTTPError as exc:
        msg = {401:"密钥无效，请检查密钥。",403:"访问被拒绝。",429:"请求受限，请稍后再试。"}
        raise ValueError(f"验证失败 HTTP {exc.code} " + msg.get(exc.code,"请稍后重试。"))
    except (OSError, ValueError, AttributeError):
        raise ValueError("无法获取 DeepSeek 模型列表。可先仅保存，稍后再验证。")


def check(key):
    payload = dict(model=MODEL, messages=[dict(role="user", content="Reply only OK")],
                   thinking={"type":"disabled"}, max_tokens=8, stream=False)
    req = Request(URL, json.dumps(payload).encode(),
                  {"Authorization":"Bearer "+key, "Content-Type":"application/json"})
    try:
        with urlopen(req, timeout=30) as response:
            data = json.load(response)
        if not data["choices"][0]["message"]["content"].strip():
            raise ValueError()
    except HTTPError as exc:
        msg = {401:"密钥无效，请检查新密钥。",402:"请检查可用余额。",429:"请求受限，请稍后再试。"}
        raise ValueError(f"验证失败 HTTP {exc.code} " + msg.get(exc.code,"请稍后重试。"))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise ValueError("无法确认连接，请检查网络和服务状态。")
    return (data.get("usage") or {}).get("total_tokens","未知")

if __name__ == "__main__":
    print("启动前会向 DeepSeek 发送一次微量计费的连通测试，不含项目内容。")
    key = getpass.getpass("粘贴 DeepSeek API Key（输入隐藏），按回车启动：").strip()
    if not key or not key.isascii() or not key.isprintable():
        raise SystemExit("密钥为空或格式错误")
    try:
        print("DeepSeek Flash 调用成功，验证用量", check(key), "tokens")
    except ValueError as exc:
        raise SystemExit(str(exc))
    os.environ.update(DEVPILOT_URL=URL,
                      DEVPILOT_MODEL=MODEL, DEVPILOT_KEY=key,
                      DEVPILOT_PORT="8766")
    runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
