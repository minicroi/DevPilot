"""Download the two pinned BGE assets into the project."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import subprocess

ROOT = Path(__file__).resolve().parent / ".models" / "bge-small-en-v1.5"
REPO = "Xenova/bge-small-en-v1.5"
REVISION = "ea104dacec62c0de699686887e3f920caeb4f3e3"
FILES = {"onnx/model_quantized.onnx":"6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4",
         "tokenizer.json":"d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"}

def download(name):
    dest = ROOT / Path(name).name
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()==FILES[name]:
        return
    part = dest.with_suffix(".part")
    for prefix in [f"https://huggingface.co/{REPO}/resolve/{REVISION}/",
                   f"https://hf-mirror.com/{REPO}/resolve/{REVISION}/"]:
        result = subprocess.run(["curl","-fsSL","--connect-timeout","15","--max-time","240","-o",str(part),prefix+name])
        if result.returncode==0 and hashlib.sha256(part.read_bytes()).hexdigest()==FILES[name]:
            part.replace(dest)
            print("Verified",dest.name,flush=True)
            return
    raise RuntimeError("模型下载或校验失败 "+name)

if __name__=="__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(download,FILES))
