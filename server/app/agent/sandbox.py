"""跑模型写的 Python：算数、分析用户发来的表格、画图、生成表格文件。

三种方式（CODE_SANDBOX）：
- docker：每次起一个一次性容器，不联网、根目录只读、限内存/CPU/进程数、非 root。对外开放的部署用这个。
- local：本机子进程，隔离靠操作系统：
  - macOS：sandbox-exec 断网、不许读家目录（Python 自己的库除外）、不许写工作目录以外的地方、不许启动 Python 以外的程序；
  - Linux：bubblewrap（bwrap）新开一套命名空间，断网，只把系统库、Python 和工作目录挂进去，看不到别的文件；没装 bwrap 就不提供；
  - 另外清空环境变量（不带任何密钥）、限 CPU 时间和单个文件大小，解释器里再装一层审计钩子（禁止联网、起子进程、加载 C 库，
    钩子的状态放在代码拿不到的闭包里）。macOS 不支持限制内存。
- off：不提供这个工具。

代码在 main.py 里跑；用户的文件放在 in/ 下；写到 out/ 的文件（图、表格）存成附件发给用户；画了图没保存的自动存成 out/figure-N.png。
运行期间每半秒看一次工作目录，写超过 200 MB 或 2000 个文件就停掉。
"""

import asyncio
import json
import logging
import os
import platform
import shutil
import signal
import stat
import sys
import tempfile
import time
from pathlib import Path

from ..config import get_settings

log = logging.getLogger(__name__)

OUT_MAX_FILES = 6
OUT_MAX_BYTES = 8 * 1024 * 1024
STREAM_CAP = 64 * 1024
WORK_MAX_BYTES = 200 * 1024 * 1024
WORK_MAX_FILES = 2000
QUEUE_WAIT = 90  # 排队等空位最多等多久（不算进运行时间）
_sem = asyncio.Semaphore(2)
_probe: dict = {}

IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
             ".gif": "image/gif", ".webp": "image/webp"}
FILE_EXT = {".csv": "text/csv", ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".pdf": "application/pdf", ".html": "text/html"}

MATPLOTLIBRC = """backend: Agg
font.sans-serif: Noto Sans CJK SC, Source Han Sans SC, PingFang SC, Hiragino Sans GB, Heiti SC, WenQuanYi Micro Hei, Microsoft YaHei, SimHei, Arial Unicode MS, DejaVu Sans
font.family: sans-serif
axes.unicode_minus: False
figure.dpi: 110
savefig.dpi: 160
savefig.bbox: tight
"""

# 在沙箱里先跑的引导代码：设资源上限、装审计钩子，再执行 main.py。
# 钩子用到的东西都是函数里的不可变局部变量，装好后把函数和配置都删掉，用户代码没法直接改。
# 这一层只是多一道关：真正的边界是外面的系统沙箱（sandbox-exec / bubblewrap / docker）。
RUNNER = r'''
import os, sys

def _install(cfg):
    try:
        import resource
        for k, v in ((resource.RLIMIT_CPU, cfg["cpu"]), (resource.RLIMIT_FSIZE, 50 * 1024 * 1024),
                     (resource.RLIMIT_CORE, 0)):
            try:
                resource.setrlimit(k, (v, v))
            except (ValueError, OSError):
                pass
        if sys.platform.startswith("linux"):
            try:
                resource.setrlimit(resource.RLIMIT_AS, (cfg["mem"], cfg["mem"]))
            except (ValueError, OSError):
                pass
    except ImportError:
        pass
    sep = os.sep
    work = os.path.realpath(os.getcwd())
    write = tuple([work] + [os.path.realpath(p) for p in cfg["write"]])
    read = write + tuple(os.path.realpath(p) for p in list(cfg["read"]) + [
        sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix] + [p for p in sys.path if p])
    dev = frozenset({"/dev/null", "/dev/urandom", "/dev/random", "/dev/zero", "/dev/tty", "/etc/localtime"})
    events = frozenset({
        "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.kill", "os.killpg",
        "subprocess.Popen", "pty.spawn", "socket.connect", "socket.bind", "socket.getaddrinfo",
        "socket.gethostbyname", "socket.gethostbyaddr", "socket.sendto", "socket.sendmsg", "ctypes.dlopen",
        "ctypes.dlsym", "ctypes.cdata", "ctypes.call_function", "urllib.Request", "webbrowser.open",
        "os.setuid", "os.setgid", "os.chroot", "sys.remote_exec", "gc.get_objects", "gc.get_referrers",
        "gc.get_referents", "sys.addaudithook"})
    no_import = frozenset({"ctypes", "_ctypes", "_posixsubprocess", "multiprocessing", "_multiprocessing", "_winapi"})
    path_events = frozenset({"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown",
                             "os.symlink", "os.link", "os.truncate", "os.utime", "shutil.rmtree", "shutil.copyfile",
                             "shutil.move"})
    list_events = frozenset({"os.listdir", "os.scandir"})
    realpath, fsdecode = os.path.realpath, os.fsdecode
    wr_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def under(p, roots):
        try:
            rp = realpath(fsdecode(p))
        except (TypeError, ValueError):
            return False
        return rp in dev or any(rp == r or rp.startswith(r.rstrip(sep) + sep) for r in roots)

    def hook(event, args):
        if event in events:
            raise PermissionError("沙箱里不能做这件事（" + event + "）")
        if event == "import":
            name = (args[0] or "").split(".")[0] if args else ""
            if name in no_import:
                raise ImportError("沙箱里不能用 " + name)
            return
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            if isinstance(path, int) or path is None:
                return
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
                      (isinstance(flags, int) and bool(flags & wr_flags))
            if not under(path, write if writing else read):
                raise PermissionError("沙箱里不能" + ("写" if writing else "读") + "这个位置")
            return
        if event in path_events:
            for p in args[:2]:
                if isinstance(p, (str, bytes, os.PathLike)) and not under(p, write):
                    raise PermissionError("沙箱里只能改工作目录里的文件")
            return
        if event in list_events:
            p = args[0] if args else "."
            if isinstance(p, (str, bytes, os.PathLike)) and not under(p or ".", read):
                raise PermissionError("沙箱里不能看这个目录")

    sys.addaudithook(hook)

import logging as _logging, traceback as _tb
_logging.getLogger("matplotlib").setLevel(_logging.ERROR)
os.makedirs("out", exist_ok=True)
with open("main.py", encoding="utf-8") as _f:
    _src = _f.read()
_install(__CFG__)
del _install
_g = {"__name__": "__main__", "__file__": "main.py"}
_ok = True
try:
    exec(compile(_src, "main.py", "exec"), _g)
except SystemExit as _e:
    _ok = _e.code in (None, 0)
except BaseException:
    _ok = False
    _tb.print_exc(limit=6)
_plt = sys.modules.get("matplotlib.pyplot")
if _plt is not None:
    try:
        if not [n for n in os.listdir("out") if n.lower().endswith((".png", ".jpg", ".jpeg", ".svg"))]:
            for _i, _n in enumerate(_plt.get_fignums()[:4]):
                _plt.figure(_n).savefig("out/figure-%d.png" % (_i + 1))
    except BaseException:
        _tb.print_exc(limit=2)
sys.stdout.flush()
sys.exit(0 if _ok else 1)
'''


def mode() -> str:
    m = (get_settings().code_sandbox or "").strip().lower()
    return m if m in ("docker", "local") else "off"


def available() -> tuple[bool, str]:
    m = mode()
    if m == "off":
        return False, "服务端没开代码运行（CODE_SANDBOX）"
    if m == "docker" and not shutil.which(get_settings().code_docker_bin or "docker"):
        return False, "服务端没装 docker"
    if m == "local":
        system = platform.system()
        if system == "Darwin" and not os.path.exists("/usr/bin/sandbox-exec"):
            return False, "这台 Mac 没有 sandbox-exec"
        if system == "Linux" and not shutil.which("bwrap"):
            return False, "Linux 上本机方式要装 bubblewrap（apt install bubblewrap），或者改用 docker"
        if system not in ("Darwin", "Linux"):
            return False, "这个系统上只能用 docker 方式"
    return True, ""


def _python() -> str:
    return get_settings().code_python or sys.executable


def _python_roots() -> list[str]:
    """本机方式要挂进沙箱 / 允许读的 Python 目录：虚拟环境本身和它指向的那份 Python。"""
    exe = _python()
    roots = {os.path.realpath(os.path.dirname(os.path.dirname(os.path.realpath(exe)))),
             os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(exe))))}
    if exe == sys.executable:
        roots |= {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix)}
    return sorted(r for r in roots if r and r != "/")


def _cache_dir() -> Path:
    # 放在系统临时目录：数据目录在沙箱里不许读
    p = Path(tempfile.gettempdir()).resolve() / "pa-sandbox-cache" / "mpl"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _secret_paths() -> list[str]:
    """本机方式下明确不许读的位置：数据目录、上传目录、.env。"""
    st = get_settings()
    out = [str(Path(st.upload_dir).resolve().parent), str(Path(st.upload_dir).resolve()), str(Path(".env").resolve())]
    if st.database_url.startswith("sqlite"):
        out.append(str(Path(st.database_url.split("///", 1)[-1]).resolve().parent))
    return out


def _font_dirs() -> list[str]:
    dirs = ["/usr/share/fonts", "/usr/local/share/fonts", "/etc/fonts", "/usr/share/zoneinfo",
            "/System/Library/Fonts", "/Library/Fonts", "/System/Library/AssetsV2", "/usr/share/fontconfig",
            "/var/db/timezone"]
    return [d for d in dirs if os.path.isdir(d)]


def _sbpl(work: str, cache: str) -> str:
    """macOS sandbox-exec 规则：断网；只许写工作目录和图表缓存；家目录整个不许读（Python 自己的目录除外）；
    数据目录和 .env 不许读；只许启动 Python 本身（框架版 Python 会再拉起 Python.app，所以按目录放行）。"""
    q = lambda p: json.dumps(os.path.realpath(p))  # noqa: E731
    roots = _python_roots()
    allow_read = "".join(f"(allow file-read* (subpath {q(p)}))" for p in roots + [work, cache])
    deny_secret = "".join(f"(deny file-read* (subpath {q(p)}))" for p in _secret_paths())
    exec_ok = "".join(f"(subpath {q(p)})" for p in roots)
    return ("(version 1)(allow default)(deny network*)"
            f"(deny file-write* (subpath \"/\"))(allow file-write* (subpath {q(work)}) (subpath {q(cache)})"
            " (literal \"/dev/null\") (literal \"/dev/tty\"))"
            f"(deny file-read* (subpath {q(str(Path.home()))})){allow_read}{deny_secret}"
            f"(deny process-exec*)(allow process-exec* {exec_ok})"
            "(deny signal)(allow signal (target self))")


def _bwrap(work: str, cache: str, argv: list[str]) -> list[str]:
    """Linux bubblewrap：新的网络、进程、用户命名空间；只读挂系统库和 Python，读写挂工作目录。"""
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for p in ("/lib", "/lib64", "/lib32", "/bin", "/sbin", "/etc/fonts", "/etc/localtime", "/etc/ld.so.cache",
              "/etc/alternatives"):
        cmd += ["--ro-bind-try", p, p]
    for p in _python_roots():
        if not p.startswith("/usr/"):
            cmd += ["--ro-bind-try", p, p]
    cmd += ["--bind", work, work, "--bind", cache, cache, "--chdir", work]
    return cmd + argv


async def libraries() -> list[str]:
    """沙箱里装了哪些常用库（写进系统提示，模型就不会去 import 没有的）。查一次记住。"""
    if "libs" in _probe:
        return _probe["libs"]
    names = ["numpy", "pandas", "matplotlib", "openpyxl", "PIL", "docx", "scipy"]
    found: list[str] = []
    if mode() == "local":
        code = "import importlib.util as u;print(','.join(n for n in %r if u.find_spec(n)))" % (names,)
        try:
            p = await asyncio.create_subprocess_exec(_python(), "-I", "-c", code, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"})
            out, _ = await asyncio.wait_for(p.communicate(), 15)
            found = [x for x in out.decode().strip().split(",") if x]
        except Exception:  # noqa: BLE001
            found = []
    elif mode() == "docker":
        found = ["numpy", "pandas", "matplotlib", "openpyxl", "PIL", "docx"]  # 见 server/sandbox/Dockerfile
    _probe["libs"] = found
    return found


async def _read_capped(stream, cap: int) -> tuple[bytes, bool]:
    buf, cut = bytearray(), False
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        if len(buf) < cap:
            buf += chunk[: cap - len(buf)]
        else:
            cut = True  # 后面的丢掉，但要读完，免得子进程卡在写管道上
    return bytes(buf), cut or len(buf) >= cap


def _work_usage(work: str) -> tuple[int, int]:
    total = files = 0
    for root, _dirs, names in os.walk(work):
        for n in names:
            files += 1
            try:
                total += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass
    return total, files


async def _watch_disk(work: str, proc, flag: dict) -> None:
    """运行期间看着工作目录，写太多就停掉（单个文件有 50 MB 上限，但不限个数）。"""
    while proc.returncode is None:
        await asyncio.sleep(0.5)
        total, files = await asyncio.to_thread(_work_usage, work)
        if total > WORK_MAX_BYTES or files > WORK_MAX_FILES:
            flag["disk"] = True
            _kill(proc)
            return


async def run(code: str, inputs: list[tuple[str, bytes]] | None = None, timeout: float | None = None) -> dict:
    """返回 {ok, stdout, error, ms, timed_out, outputs: [(name, bytes, mime)]}。排队时间不算进运行时间。"""
    st = get_settings()
    timeout = timeout or st.code_timeout
    m = mode()
    if not available()[0]:
        return {"ok": False, "stdout": "", "error": available()[1], "ms": 0, "timed_out": False, "outputs": []}
    try:
        await asyncio.wait_for(_sem.acquire(), QUEUE_WAIT)
    except TimeoutError:
        return {"ok": False, "stdout": "", "error": "同时在算的太多，过一会儿再试", "ms": 0, "timed_out": False,
                "outputs": []}
    work = tempfile.mkdtemp(prefix="pa-code-")
    try:
        return await _run_in(work, m, code, inputs or [], timeout)
    finally:
        _sem.release()
        shutil.rmtree(work, ignore_errors=True)


async def _run_in(work: str, m: str, code: str, inputs: list[tuple[str, bytes]], timeout: float) -> dict:
    st = get_settings()
    wp = Path(work)
    (wp / "in").mkdir()
    (wp / "out").mkdir()
    taken = set()
    for name, data in inputs:
        safe = Path(name).name.replace("/", "_")[:120] or "file"
        while safe in taken:
            safe = "_" + safe
        taken.add(safe)
        (wp / "in" / safe).write_bytes(data)
    (wp / "main.py").write_text(code, encoding="utf-8")
    (wp / "matplotlibrc").write_text(MATPLOTLIBRC, encoding="utf-8")
    cache = str(_cache_dir()) if m == "local" else "/opt/mpl"  # docker：镜像里预先建好的字体缓存
    # 地址空间上限给内存的两倍：numpy、pandas 光加载就要占几百 MB 虚拟地址，实际内存用不了那么多
    cfg = {"cpu": int(timeout) + 2, "mem": st.code_memory_mb * 2 * 1024 * 1024,
           "write": [cache], "read": _font_dirs() if m == "local" else []}
    (wp / ".runner.py").write_text(RUNNER.replace("__CFG__", repr(cfg)), encoding="utf-8")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": work if m == "local" else "/work", "LANG": "C.UTF-8",
           "MPLBACKEND": "Agg", "MPLCONFIGDIR": cache, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1"}
    cname = ""
    if m == "docker":
        os.chmod(work, 0o777)
        for p in wp.rglob("*"):
            os.chmod(p, 0o777 if p.is_dir() else 0o666)
        cname = f"pa-code-{os.path.basename(work)[-12:]}"
        cmd = [st.code_docker_bin or "docker", "run", "--rm", "-i", "--name", cname, "--network", "none",
               "--memory", f"{st.code_memory_mb}m", "--cpus", "1", "--pids-limit", "128", "--read-only",
               "--tmpfs", "/tmp:size=64m", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", "65534:65534", "-v", f"{work}:/work", "-w", "/work",
               *sum((["-e", f"{k}={v}"] for k, v in env.items() if k != "PATH"), []),
               st.code_docker_image, "python", "-I", "-B", "/work/.runner.py"]
        env_run = {"PATH": env["PATH"]}
    else:
        argv = [_python(), "-I", "-B", "-X", "utf8", str(wp / ".runner.py")]
        if platform.system() == "Darwin":
            cmd = ["/usr/bin/sandbox-exec", "-p", _sbpl(work, cache), *argv]
        else:
            cmd = _bwrap(work, cache, [x for kv in env.items() for x in ("--setenv", *kv)] + argv)
        env_run = env
    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_exec(*cmd, cwd=work, env=env_run, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                start_new_session=True)
    flag: dict = {}
    watcher = asyncio.create_task(_watch_disk(work, proc, flag))
    timed_out = False
    try:
        try:
            (out, out_cut), (err, _) = await asyncio.wait_for(
                asyncio.gather(_read_capped(proc.stdout, STREAM_CAP), _read_capped(proc.stderr, STREAM_CAP)),
                timeout + (15 if m == "docker" else 3))
            rc = await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            timed_out = True
            out, out_cut, err, rc = b"", False, b"", -9
    except BaseException:
        # 被上层取消（用户停了、整轮出错）：进程和容器也要停掉，不能留着
        await _stop(proc, cname)
        raise
    finally:
        watcher.cancel()
    # 跑完（或超时）都把整个进程组和容器停掉：不给后台留下子进程，收文件时也不会有人在改
    await _stop(proc, cname)
    ms = int((time.monotonic() - t0) * 1000)
    stdout = out.decode("utf-8", "replace") + ("\n…（输出太长，后面的省略了）" if out_cut else "")
    error = ""
    if flag.get("disk"):
        error = "写的文件太多或太大（工作目录上限 200 MB、2000 个文件），停掉了"
    elif timed_out:
        error = f"运行超过 {int(timeout)} 秒，停掉了。数据大的话先抽样，或者把循环改成向量运算"
    elif rc != 0:
        error = _clean_err(err.decode("utf-8", "replace"), work) or f"退出码 {rc}"
    ok = rc == 0 and not timed_out and not flag.get("disk")
    return {"ok": ok, "stdout": stdout.strip(), "error": error, "ms": ms, "timed_out": timed_out,
            "outputs": _collect(wp) if ok or rc == 1 else []}


async def _stop(proc, cname: str) -> None:
    _kill(proc)
    if cname:  # 杀掉 docker 客户端不会停容器，要单独停
        try:
            k = await asyncio.create_subprocess_exec(get_settings().code_docker_bin or "docker", "kill", cname,
                                                     stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(k.wait(), 10)
        except Exception:  # noqa: BLE001
            pass
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except (TimeoutError, ProcessLookupError):
        pass


def _kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _clean_err(err: str, work: str) -> str:
    """只留最后几行，去掉临时目录路径和引导代码的栈帧。"""
    lines = [ln.replace(work + "/", "").replace("/work/", "") for ln in err.strip().splitlines()]
    lines = [ln for ln in lines if ".runner.py" not in ln]
    return "\n".join(lines[-12:])[-1500:]


def _collect(wp: Path) -> list[tuple[str, bytes, str]]:
    """收 out/ 里的文件。读文件的是没有沙箱的服务进程，所以：目录和文件都不跟符号链接（O_NOFOLLOW），
    只收普通文件、而且只有一个链接（硬链接到 .env 这类文件的不收）。"""
    out = []
    flags_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dfd = os.open(str(wp / "out"), flags_dir)
    except OSError:
        return []
    try:
        for name in sorted(os.listdir(dfd)):
            if len(out) >= OUT_MAX_FILES:
                break
            ext = os.path.splitext(name)[1].lower()
            mime = IMAGE_EXT.get(ext) or FILE_EXT.get(ext)
            if not mime:
                continue
            try:
                fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
            except OSError:
                continue
            try:
                stt = os.fstat(fd)
                if not stat.S_ISREG(stt.st_mode) or stt.st_nlink != 1 or not 0 < stt.st_size <= OUT_MAX_BYTES:
                    continue
                with os.fdopen(os.dup(fd), "rb") as f:
                    data = f.read(OUT_MAX_BYTES + 1)
            finally:
                os.close(fd)
            if 0 < len(data) <= OUT_MAX_BYTES:
                out.append((name, data, mime))
    finally:
        os.close(dfd)
    return out
