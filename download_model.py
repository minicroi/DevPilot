"""Download the two pinned MiniLM assets into the project."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import subprocess

ROOT = Path(__file__).resolve().parent / ".models"
REPO = "Xenova/paraphrase-multilingual-MiniLM-L12-v2"
FILES = {"onnx/model_quantized.onnx":"66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc",
         "tokenizer.json":"b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441"}

def download(name):
    dest = ROOT / Path(name).name
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()==FILES[name]:
        return
    part = dest.with_suffix(".part")
    for prefix in [f"https://modelscope.cn/models/{REPO}/resolve/master/",
                   f"https://hf-mirror.com/{REPO}/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900/"]:
        result = subprocess.run(["curl","-fsSL","--connect-timeout","15","--max-time","240","-o",str(part),prefix+name])
        if result.returncode==0 and hashlib.sha256(part.read_bytes()).hexdigest()==FILES[name]:
            part.replace(dest)
            print("Verified",dest.name,flush=True)
            return
    raise RuntimeError("模型下载或校验失败 "+name)

if __name__=="__main__":
    ROOT.mkdir(exist_ok=True)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(download,FILES))
