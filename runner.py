"""Fixed Python entry, isolated Docker execution, bounded output streams."""
import shlex
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RunConfig:
    entry: str
    args: tuple = ()
    timeout: int = 45

    @classmethod
    def parse(cls, files, entry, arguments="", timeout=45):
        if not isinstance(entry,str) or entry not in files or not entry.endswith(".py"):
            raise ValueError("请在工作区选择已有的 Python 入口文件。")
        if not isinstance(arguments,str) or len(arguments)>2000 or "\x00" in arguments:
            raise ValueError("运行参数无效或超过 2000 字符。")
        if type(timeout) is not int or not 1 <= timeout <= 45:
            raise ValueError("超时应为 1 到 45 秒。")
        try:
            args=shlex.split(arguments)
        except ValueError:
            raise ValueError("请检查参数中的引号是否配对。")
        return cls(entry,tuple(args),timeout)

    def with_args(self, args):
        if (not isinstance(args,list) or len(args)>128 or
            any(not isinstance(v,str) or "\x00" in v for v in args) or
            len(" ".join(args))>2000):
            raise ValueError("args 须为字符串数组，最多 128 项、2000 字符，不含空字符。")
        return RunConfig(self.entry, tuple(args), self.timeout)

    def public(self):
        return dict(entry=self.entry,arguments=shlex.join(self.args),timeout=self.timeout)


def _tail(stream, result, name):
    data=b""
    with stream:
        for block in iter(lambda:stream.read(8192),b""):
            data+=block
            if len(data)>4000:
                result[name+"_truncated"]=True
                data=data[-4000:]
    result[name]=data.decode("utf8","replace")


def run_program(files, config):
    from core import IMAGE, safe
    if not config or config.entry not in files or not config.entry.endswith(".py"):
        raise ValueError("请先选择 Python 入口。")
    result=dict(run_id=uuid.uuid4().hex[:12],entry=config.entry,args=list(config.args),
                timeout_seconds=config.timeout,exit_code=None,timeout=False,stdout="",stderr="")
    with tempfile.TemporaryDirectory() as folder:
        for name,content in files.items():
            path=Path(folder)/safe(name)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(content)
        tag="devpilot-"+uuid.uuid4().hex
        cmd=["docker","run","--rm","--pull=never","--name",tag,"--network=none","--read-only",
             "--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=64","--memory=256m",
             "--cpus=1","--tmpfs","/tmp:size=32m","-v",folder+":/src:ro","-w","/src",
             IMAGE,"python","-B","-u","/src/"+safe(config.entry),*config.args]
        start=time.monotonic()
        try:
            proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        except OSError as exc:
            result.update(stderr="无法启动 Docker："+str(exc),duration_ms=0)
            return result
        readers=[threading.Thread(target=_tail,args=(getattr(proc,k),result,k)) for k in ("stdout","stderr")]
        try:
            for thread in readers:
                thread.start()
            result["exit_code"]=proc.wait(timeout=config.timeout)
        except subprocess.TimeoutExpired:
            result["timeout"]=True
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
                try:
                    subprocess.run(["docker","rm","-f",tag],capture_output=True,timeout=1.5)
                except (OSError,subprocess.TimeoutExpired):
                    pass
            for thread in readers:
                if thread.ident:
                    thread.join()
        result["duration_ms"]=round((time.monotonic()-start)*1000)
    return result
