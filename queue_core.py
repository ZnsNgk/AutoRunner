"""单机任务队列：JSON 原子存储、进程组管理及 GPU 调度（仅 Linux）。"""
from __future__ import annotations

import csv
import fcntl
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable
from i18n import tr


ACTIVE = {"queued", "running"}


def timestamp():
    return time.time()


class Store:
    def __init__(self, directory=None):
        self.root = Path(directory or "~/.auto_run").expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "logs").mkdir(exist_ok=True)
        self.path = self.root / "state.json"

    def _load(self):
        if not self.path.exists():
            return {"version": 1, "next_task_id": 1, "next_env_id": 1,
                    "tasks": [], "env_jobs": [], "scheduler": {}}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if (state["version"] != 1 or not isinstance(state["tasks"], list)
                    or not isinstance(state["env_jobs"], list)
                    or not isinstance(state["scheduler"], dict)
                    or not isinstance(state["next_task_id"], int)
                    or not isinstance(state["next_env_id"], int)):
                raise ValueError("状态结构不正确")
            return state
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"JSON 状态损坏，原文件已保留：{self.path} ({exc})") from exc

    def read(self):
        with (self.root / "state.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            return self._load()

    def change(self, update: Callable):
        # 锁定单独的 lock 文件；state.json 会被原子替换，不能锁它的旧 inode。
        with (self.root / "state.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = self._load()
            result = update(state)
            fd, name = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=self.root)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(state, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, self.path)
                directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return result


def batch_commands(text):
    commands = []
    for number, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\x00" in line:
            raise ValueError(f"第 {number} 行包含 NUL 字符")
        commands.append(line)
    if not commands:
        raise ValueError("没有有效命令")
    return commands


def normalize_gpu_model(value):
    # 与 NebulaGrid 一致：只忽略大小写和空白，不把相近型号当成同一型号。
    return "".join(value.lower().split())


def submit(store, commands, *, name="", env="", env_path="", gpus=1, cwd=None, gpu_types=None):
    if not commands:
        raise ValueError("没有命令")
    if not isinstance(gpus, int) or gpus < 0:
        raise ValueError("GPU 数量必须是非负整数")
    models = []
    seen = set()
    for model in gpu_types or []:
        if not isinstance(model, str) or not model.strip() or any(c in model for c in "\n\r\x00"):
            raise ValueError("GPU 型号必须是非空单行文本")
        key = normalize_gpu_model(model)
        if key not in seen:
            models.append(model.strip())
            seen.add(key)
    if gpus == 0 and models:
        raise ValueError("CPU 任务不能指定 GPU 型号")
    folder = Path(cwd or os.getcwd()).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f"工作目录不存在：{folder}")
    for index, command in enumerate(commands, 1):
        if not command.strip() or any(c in command for c in "\n\r\x00"):
            raise ValueError(f"第 {index} 条命令必须是非空单行，不能包含 NUL")

    def update(state):
        items = []
        for command in commands:
            task_id = state["next_task_id"]
            state["next_task_id"] += 1
            item = dict(id=task_id, name=name or f"task-{task_id}", env=env,
                        env_path=env_path, gpus=gpus, gpu_types=models.copy(), cwd=str(folder), command=command,
                        state="queued", gpu_ids=[], gpu_models=[], created_at=timestamp(), started_at=None,
                        finished_at=None, return_code=None, pid=None, reason="",
                        cancel_requested=False, log_path=str(store.root / "logs" / f"task-{task_id}.log"))
            state["tasks"].append(item)
            items.append(item)
        return items
    return store.change(update)


def get_task(store, task_id):
    for item in store.read()["tasks"]:
        if item["id"] == task_id:
            return item
    raise ValueError(f"任务不存在：{task_id}")


def cancel(store, task_id):
    def update(state):
        task = next((t for t in state["tasks"] if t["id"] == task_id), None)
        if task is None:
            raise ValueError(f"任务不存在：{task_id}")
        if task["state"] == "queued":
            task.update(state="cancelled", finished_at=timestamp(), reason="用户取消")
        elif task["state"] == "running":
            task["cancel_requested"] = True
        return task
    return store.change(update)


def log_command(path):
    return "tail -n 100 -f -- " + shlex.quote(str(path))


def query_gpus():
    result = subprocess.run(["nvidia-smi", "--query-gpu=index,uuid,name,memory.used,memory.total,utilization.gpu",
                             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "nvidia-smi 查询失败")
    cards = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 6:
            raise ValueError("无法识别 nvidia-smi 输出")
        idx, uuid, name, used, total, util = [s.strip() for s in row]
        cards.append(dict(index=int(idx), uuid=uuid, name=name, used=used, total=total, util=util))
    return cards


def group_alive(pgid):
    if not pgid:
        return False
    # 排除已经退出但尚未被 init 回收的僵尸，避免无意义地阻塞重启。
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                if int(fields[2]) == pgid and fields[0] != "Z":
                    return True
            except (OSError, ValueError, IndexError):
                pass
    return False


def signal_group(pid, sig):
    if pid:
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            pass


def environment_block(state, path):
    if not path:
        return ""
    jobs = [j for j in state["env_jobs"] if j["target"] == path]
    if not jobs:
        return ""
    # 排队中的维护也立即阻止派发，避免修复和实验启动之间的竞争。
    if any(j["state"] in ACTIVE for j in jobs):
        return "环境正在等待或执行导入／修复"
    if jobs[-1]["state"] != "succeeded":
        return "环境检查失败或操作中断，请先修复（E）"
    return ""


class Runner:
    def __init__(self, store, *, devices=None, max_running=None, conda_exe=None, poll=2, grace=10):
        self.store = store
        self.devices = devices
        self.max_running = max_running
        self.conda_exe = conda_exe
        self.poll = poll
        self.grace = grace
        self.stopping = False
        self.live = {}
        self.cards = []
        self.gpu_error = ""
        self.conda_error = ""

    def stop(self, *_):
        self.stopping = True

    def _patch(self, kind, ident, **fields):
        def update(state):
            next(t for t in state[kind] if t["id"] == ident).update(fields)
        self.store.change(update)

    def _recover(self):
        def update(state):
            for kind in ("tasks", "env_jobs"):
                for item in state[kind]:
                    if item["state"] == "running" and group_alive(item.get("pid")):
                        raise RuntimeError(f"旧进程组 {item['pid']} 仍存在，请先检查并清理后重启")
            for kind in ("tasks", "env_jobs"):
                for item in state[kind]:
                    if item["state"] == "running":
                        item.update(state="interrupted", finished_at=timestamp(), reason="上次调度器异常退出")
        self.store.change(update)

    def refresh_gpus(self):
        if self.devices == []:
            self.cards, self.gpu_error = [], ""
            return
        try:
            cards = query_gpus()
            if self.devices is not None:
                missing = set(self.devices) - {c["index"] for c in cards}
                if missing:
                    raise ValueError(f"指定卡号不存在：{sorted(missing)}")
                cards = [c for c in cards if c["index"] in self.devices]
            self.cards, self.gpu_error = cards, ""
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            self.cards, self.gpu_error = [], str(exc)

    def heartbeat(self, online=True):
        def update(state):
            state["scheduler"] = dict(pid=os.getpid(), heartbeat=timestamp(), online=online,
                                      gpus=self.cards, gpu_error=self.gpu_error,
                                      conda_exe=self.conda_exe or "", conda_error=self.conda_error,
                                      max_running=self.max_running or max(1, len(self.cards)))
        self.store.change(update)

    def reap(self):
        snapshot = self.store.read()
        for key, entry in list(self.live.items()):
            kind, ident = key
            proc = entry["proc"]
            item = next(t for t in snapshot[kind] if t["id"] == ident)
            cancelled = item.get("cancel_requested", False)
            code = proc.poll()
            # shell 提前结束仍要收掉同组子进程，避免释放 GPU 后残留实验继续占卡。
            if (cancelled or code is not None) and entry.get("deadline") is None:
                signal_group(proc.pid, signal.SIGTERM)
                entry["deadline"] = time.monotonic() + self.grace
            if entry.get("deadline") is not None and group_alive(proc.pid):
                if time.monotonic() >= entry["deadline"]:
                    signal_group(proc.pid, signal.SIGKILL)
                continue
            if code is None:
                continue
            status = "cancelled" if cancelled else ("succeeded" if code == 0 else "failed")
            self._patch(kind, ident, state=status, return_code=code, finished_at=timestamp())
            entry["log"].close()
            del self.live[key]

    def _claim(self, kind, ident, cards=None):
        def update(state):
            item = next(t for t in state[kind] if t["id"] == ident)
            if item["state"] != "queued":
                return None
            if kind == "tasks" and environment_block(state, item["env_path"]):
                return None
            if kind == "env_jobs" and any(t["state"] == "running" and t["env_path"] == item["target"] for t in state["tasks"]):
                return None
            item.update(state="running", started_at=timestamp(), reason="", pid=None)
            if kind == "tasks":
                item["gpu_ids"] = [c["index"] for c in cards or []]
                # 与 gpu_ids 按位置对应；历史记录无需依赖当前硬件信息。
                item["gpu_models"] = [c.get("name", "") for c in cards or []]
            return item.copy()
        return self.store.change(update)

    def launch(self, kind, item, cards=None):
        from env_tools import activation_command
        cards = cards or []
        item = self._claim(kind, item["id"], cards)
        if not item:
            return
        stream = None
        try:
            stream = open(item["log_path"], "a", encoding="utf-8", buffering=1)
            stream.write(tr(f"[{time.strftime('%F %T')}] 开始 {kind} #{item['id']}\n"))
            environ = os.environ.copy()
            environ["PYTHONUNBUFFERED"] = "1"
            if kind == "tasks":
                environ["CUDA_VISIBLE_DEVICES"] = ",".join(c["uuid"] for c in cards)
                command = activation_command(self.conda_exe, item["env_path"], item["command"])
                args, cwd = ["bash", "-o", "pipefail", "-c", command], item["cwd"]
            else:
                args = [sys.executable, str(Path(__file__).with_name("auto_run.py")),
                        "--data-dir", str(self.store.root), "_env-worker", str(item["id"])]
                cwd = str(self.store.root)
            # 单独的 session 让 torchrun/子 shell 等后代一起接收停止信号。
            # 子进程先等待一个字节握手：记录 PID 前若父进程崩溃，管道 EOF 会让它退出，
            # 不留下 state 中 pid=None、实际上却已开始训练的孤儿进程。
            gated = ["bash", "-c", 'IFS= read -r ready || exit 125; exec </dev/null; exec "$@"', "auto-run-gate", *args]
            proc = subprocess.Popen(gated, cwd=cwd, env=environ, stdin=subprocess.PIPE,
                                    stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            self.live[(kind, item["id"])] = {"proc": proc, "log": stream}
            self._patch(kind, item["id"], pid=proc.pid)
            if not self.stopping:
                proc.stdin.write(b"go\n")
                proc.stdin.flush()
            proc.stdin.close()
        except Exception as exc:
            if stream:
                stream.write(tr(f"启动失败：{exc}\n"))
            if (kind, item["id"]) in self.live:
                raise  # 状态写入失败不能遗失已启动进程；由 run 的 finally 统一停止。
            if stream:
                stream.close()
            self._patch(kind, item["id"], state="failed", finished_at=timestamp(), reason=str(exc))

    def dispatch(self):
        snapshot = self.store.read()
        if not any(k[0] == "env_jobs" for k in self.live):
            job = next((j for j in snapshot["env_jobs"] if j["state"] == "queued"), None)
            if job and not self.stopping:
                self.launch("env_jobs", job)
        occupied = {g for t in snapshot["tasks"] if t["state"] == "running" for g in t["gpu_ids"]}
        pool = sorted((c for c in self.cards if self.devices is None or c["index"] in self.devices),
                      key=lambda c: c["index"])
        free = [c for c in pool if c["index"] not in occupied]
        slots = (self.max_running or max(1, len(self.cards))) - sum(k[0] == "tasks" for k in self.live)
        for task in snapshot["tasks"]:
            if self.stopping or task["state"] != "queued":
                continue
            reason = environment_block(snapshot, task["env_path"])
            if not reason and slots <= 0:
                reason = "等待并发槽位"
            if not reason and task["gpus"] and self.gpu_error:
                reason = "GPU 查询失败：" + self.gpu_error
            allowed = {normalize_gpu_model(m) for m in task.get("gpu_types", [])}
            matching = [c for c in pool if not allowed or normalize_gpu_model(c.get("name", "")) in allowed]
            available = [c for c in free if not allowed or normalize_gpu_model(c.get("name", "")) in allowed]
            if not reason and task["gpus"]:
                if allowed and not matching:
                    reason = "卡池中无匹配 GPU 型号"
                elif task["gpus"] > len(matching):
                    reason = "匹配型号的 GPU 总数不足" if allowed else "GPU 需求超过卡池总数"
                elif task["gpus"] > len(available):
                    reason = "等待匹配型号的 GPU 空闲" if allowed else "等待空闲 GPU"
            if reason:
                self._patch("tasks", task["id"], reason=reason)
                continue
            chosen = available[:task["gpus"]]
            self.launch("tasks", task, chosen)
            if ("tasks", task["id"]) in self.live:
                allocated = {c["index"] for c in chosen}
                free = [c for c in free if c["index"] not in allocated]
                slots -= 1

    def shutdown(self):
        for entry in self.live.values():
            signal_group(entry["proc"].pid, signal.SIGTERM)
        deadline = time.monotonic() + self.grace
        while time.monotonic() < deadline:
            for entry in self.live.values():
                entry["proc"].poll()
            if not any(group_alive(e["proc"].pid) for e in self.live.values()):
                break
            time.sleep(0.1)
        # 先处理全部进程，再保存状态；即使状态文件故障，也不能遗漏后面的进程组。
        for entry in self.live.values():
            signal_group(entry["proc"].pid, signal.SIGKILL)
            if entry["proc"].stdin and not entry["proc"].stdin.closed:
                entry["proc"].stdin.close()
        errors = []
        for key, entry in self.live.items():
            proc = entry["proc"]
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                code = None
            entry["log"].write(tr("\n调度器停止：任务中断，不自动重跑。\n"))
            entry["log"].close()
            try:
                self._patch(*key, state="interrupted", return_code=code, finished_at=timestamp(), reason="调度器停止")
            except Exception as exc:
                errors.append(str(exc))
        self.live.clear()
        if errors:
            raise RuntimeError("子进程已停止，但无法保存结束状态：" + "; ".join(errors))

    def run(self):
        from env_tools import discover_conda
        with (self.store.root / "runner.lock").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("这个数据目录已有调度器运行") from None
            self._recover()
            old_handlers = {s: signal.signal(s, self.stop) for s in (signal.SIGINT, signal.SIGTERM)}
            try:
                try:
                    self.conda_exe = discover_conda(self.conda_exe)["exe"]
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    if self.conda_exe:
                        raise
                    self.conda_error = str(exc)
                print(tr(f"调度器启动 PID={os.getpid()}，状态目录={self.store.root}"), flush=True)
                while not self.stopping:
                    self.reap()
                    self.refresh_gpus()
                    self.heartbeat()
                    self.dispatch()
                    end = time.monotonic() + self.poll
                    while not self.stopping and time.monotonic() < end:
                        time.sleep(0.1)
            finally:
                try:
                    self.shutdown()
                    self.heartbeat(False)
                finally:
                    for sig, handler in old_handlers.items():
                        signal.signal(sig, handler)
