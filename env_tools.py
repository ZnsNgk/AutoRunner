"""Conda 发现与保守的环境搬迁；不安装、升级或卸载用户依赖。"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

from queue_core import ACTIVE, Store, timestamp
from i18n import tr


def discover_conda(explicit=None):
    candidates = []
    home = Path.home()
    if explicit:
        candidates.append(str(Path(explicit).expanduser()))
    else:
        candidates.extend([os.environ.get("CONDA_EXE"), shutil.which("conda")])
        for rc in (".bashrc", ".bash_profile", ".profile", ".zshrc"):
            try:
                content = (home / rc).read_text(errors="replace")
            except OSError:
                continue
            blocks = re.findall(r"# >>> conda initialize >>>(.*?)# <<< conda initialize <<<", content, re.S)
            for block in blocks:
                for prefix in re.findall(r'''["']([^"'\n]+)/(?:bin/conda|etc/profile\.d/conda\.sh)["']''', block):
                    candidates.append(str(Path(prefix).expanduser() / "bin/conda"))
        for root in (home / "miniconda3", home / "anaconda3", home / "miniforge3",
                     home / "mambaforge", home / "envs/miniconda3", Path("/opt/conda")):
            candidates.append(str(root / "bin/conda"))
    found, seen = [], set()
    for raw in candidates:
        if not raw:
            continue
        path = Path(raw).expanduser().resolve()
        if path in seen:
            continue
        seen.add(path)
        try:
            result = subprocess.run([str(path), "info", "--json"], capture_output=True, text=True, timeout=12)
            if result.returncode:
                continue
            info = json.loads(result.stdout)
            if info.get("root_prefix") and info.get("envs_dirs"):
                found.append(dict(exe=str(path), **info))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    if not found:
        raise ValueError("未找到可用的 Conda，请指定 --conda-exe /路径/bin/conda")
    chosen = found[0]
    chosen["candidates"] = [item["exe"] for item in found]
    return chosen


def conda_for_store(store, explicit=None):
    remembered = store.read()["scheduler"].get("conda_exe")
    if explicit:
        return discover_conda(explicit)
    if remembered:
        try:
            return discover_conda(remembered)
        except ValueError:
            pass
    return discover_conda()


def environments(info, store=None):
    paths = {str(Path(p).resolve()) for p in info.get("envs", [])}
    for folder in info["envs_dirs"]:
        root = Path(folder)
        if root.is_dir():
            paths.update(str(p.resolve()) for p in root.iterdir()
                         if p.is_dir() and not p.name.startswith(".") and (p / "conda-meta").is_dir())
    if store:
        paths.update(j["target"] for j in store.read()["env_jobs"])
    base = str(Path(info["root_prefix"]).resolve())
    return [{"name": "base" if p == base else Path(p).name, "path": p} for p in sorted(paths)]


def resolve_env(name, info, store=None):
    if not name:
        return ""
    matches = [item["path"] for item in environments(info, store) if item["name"] == name or item["path"] == name]
    if len(matches) != 1:
        raise ValueError(f"环境不存在或名称不唯一：{name}；可填写环境绝对路径")
    return matches[0]


def activation_command(conda_exe, env_path, command):
    if not env_path:
        return command
    if not conda_exe:
        raise ValueError("没有发现 Conda，无法激活任务环境")
    hook = Path(conda_exe).parent.parent / "etc/profile.d/conda.sh"
    if not hook.is_file():
        raise ValueError(f"Conda 初始化文件不存在：{hook}")
    return f"source {shlex.quote(str(hook))} && conda activate {shlex.quote(env_path)} && {{\n{command}\n}}"


def import_destination(info, name):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name) or name == "base":
        raise ValueError("环境名只能含字母、数字、下划线、点、连字符，且不能为 base")
    for directory in info["envs_dirs"]:
        folder = Path(directory).expanduser().resolve()
        ancestor = folder
        while not ancestor.exists():
            ancestor = ancestor.parent
        if ancestor.is_dir() and os.access(ancestor, os.W_OK | os.X_OK):
            return str(folder / name)
    raise ValueError("没有可写的 Conda 环境目录")


def queue_environment(store, info, *, operation, name, archive="", old_prefix=""):
    if operation not in {"import", "repair"}:
        raise ValueError("未知环境操作")
    if old_prefix and (not old_prefix.startswith("/") or old_prefix == "/"):
        raise ValueError("旧前缀必须是 Linux 环境根目录的绝对路径，不能是 /")
    if operation == "import":
        target = import_destination(info, name)
        if any(e["name"] == name for e in environments(info)) or Path(target).exists():
            raise ValueError("同名环境已存在，不覆盖；失败的导入可使用 env-repair 检查修复")
        archive = str(Path(archive).expanduser().resolve())
        if not Path(archive).is_file() or not zipfile.is_zipfile(archive):
            raise ValueError("请选择存在且有效的 ZIP 文件")
    else:
        target = resolve_env(name, info, store)
        if target == str(Path(info["root_prefix"]).resolve()):
            raise ValueError("不对 Conda base 环境执行搬迁修复")
        if not (Path(target) / "conda-meta").is_dir():
            raise ValueError("目标不是完整的 Conda 环境目录")

    def update(state):
        if any(j["target"] == target and j["state"] in ACTIVE for j in state["env_jobs"]):
            raise ValueError("该环境已有待执行或运行中的维护操作")
        if any(t["state"] == "running" and t["env_path"] == target for t in state["tasks"]):
            raise ValueError("该环境有正在运行的任务，不能修复")
        ident = state["next_env_id"]
        state["next_env_id"] += 1
        item = dict(id=ident, operation=operation, name=name, target=target, archive=archive,
                    old_prefix=old_prefix.rstrip("/"), conda_exe=info["exe"], state="queued",
                    created_at=timestamp(), started_at=None, finished_at=None, pid=None,
                    return_code=None, reason="等待调度器", progress="排队", result={},
                    log_path=str(store.root / "logs" / f"env-{ident}.log"))
        state["env_jobs"].append(item)
        return item
    return store.change(update)


def unpack_zip(archive_path, stage):
    """先写普通文件，延后建立链接，防止通过链接父目录逃逸解压目录。"""
    links = []
    seen = set()
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            path = PurePosixPath(member.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in member.filename
                    or "\x00" in member.filename or not path.parts
                    or re.match(r"^[A-Za-z]:", member.filename)):
                raise ValueError(f"ZIP 存在不安全路径：{member.filename}")
            if path in seen:
                raise ValueError(f"ZIP 有重复成员：{member.filename}")
            seen.add(path)
            dest = stage.joinpath(*path.parts)
            mode = member.external_attr >> 16
            filetype = stat.S_IFMT(mode)
            if filetype not in (0, stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
                raise ValueError(f"ZIP 包含不支持的特殊文件：{member.filename}")
            if member.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            elif stat.S_ISLNK(mode):
                if member.file_size > 65536:
                    raise ValueError("ZIP 链接内容过长")
                links.append((dest, archive.read(member).decode("utf-8")))
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
                dest.chmod((mode & 0o777) or 0o644)
    return links


def find_root(stage):
    choices = [p for p in [stage, *stage.iterdir()] if p.is_dir()
               and (p / "conda-meta").is_dir() and (p / "bin").is_dir()]
    if len(choices) != 1:
        raise ValueError("ZIP 应包含唯一 Linux Conda 环境（bin/ 和 conda-meta/），最多一层外包装目录")
    return choices[0]


def text_files(root):
    # os.walk 不跟随目录链接；修复不触碰外部文件和体积很大的二进制包。
    for folder, _, files in os.walk(root, followlinks=False):
        for name in files:
            path = Path(folder) / name
            if path.is_symlink() or path.stat().st_size > 16 * 1024 * 1024:
                continue
            raw = path.read_bytes()
            if b"\x00" in raw:
                continue
            try:
                yield path, raw, raw.decode("utf-8")
            except UnicodeDecodeError:
                continue


def detect_prefix(root, explicit=""):
    if explicit:
        return explicit
    candidates = set()
    # 仅采信解释器 shebang、激活脚本中的环境前缀，避免把构建路径误判为待替换环境。
    for path in (root / "bin").glob("*"):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
            continue
        text = path.read_bytes()[:65536].decode("utf-8", "ignore")
        match = re.match(r"#!(/[^\r\n]+?)/bin/python[\d.]*\s*(?:\n|$)", text)
        if match:
            candidates.add(match.group(1))
        candidates.update(re.findall(r'''(?:CONDA_PREFIX|VIRTUAL_ENV)=["'](/[^"'\n]+)["']''', text))
    history = root / "conda-meta/history"
    if history.is_file():
        candidates.update(re.findall(r"^# prefix: (/.+)$", history.read_text(errors="replace"), re.M))
    candidates.discard(str(root))
    candidates.discard("/usr")
    candidates.discard("/usr/local")
    if len(candidates) > 1:
        raise ValueError("发现多个旧前缀，请填写 --old-prefix：" + ", ".join(sorted(candidates)))
    return next(iter(candidates), "")


def within(path, root):
    return path == root or root in path.parents


def restore_links(links, old_prefix, root):
    for link, value in links:
        if "\x00" in value or not value:
            raise ValueError(f"无效链接：{link}")
        if value.startswith("/"):
            if old_prefix and (value == old_prefix or value.startswith(old_prefix + "/")):
                value = str(root) + value[len(old_prefix):]
            elif not within(Path(value), root):
                raise ValueError(f"链接指向环境外：{link} -> {value}；请检查旧前缀")
        dest = (link.parent / value).resolve(strict=False)
        if not within(dest, root) or not within(link.parent.resolve(), root):
            raise ValueError(f"链接越出环境：{link} -> {value}")
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            if os.readlink(link) == value:
                continue
            link.unlink()
        link.symlink_to(value)
    # 链接链必须也留在环境内，不能因创建顺序绕过检查。
    for link, _ in links:
        if not within(link.resolve(strict=False), root):
            raise ValueError(f"链接链越出环境：{link}")


def repair_paths(root, old_prefix, backup, *, replace_text=True):
    changed = 0
    backup.mkdir(parents=True, exist_ok=True)

    def save(path):
        copy = backup / path.relative_to(root)
        copy.parent.mkdir(parents=True, exist_ok=True)
        if not os.path.lexists(copy):
            if path.is_symlink():
                copy.symlink_to(os.readlink(path))
            else:
                shutil.copy2(path, copy)

    links = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(folder) / name
            if path.is_symlink():
                value = os.readlink(path)
                if old_prefix and value.startswith(old_prefix + "/"):
                    save(path)
                links.append((path, value))
    restore_links(links, old_prefix, root)
    if replace_text and old_prefix and old_prefix != str(root):
        pattern = re.compile(re.escape(old_prefix) + r"(?=/|[\s'\"\x00:;]|$)")
        for path, raw, text in text_files(root):
            updated = pattern.sub(lambda _: str(root), text)
            if updated != text:
                save(path)
                path.write_bytes(updated.encode("utf-8"))
                changed += 1
    for path in (root / "bin").iterdir():
        if path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o111:
            save(path)
            path.chmod(path.stat().st_mode | 0o111)
            changed += 1
    return changed


def check_environment(root, conda_exe):
    python = root / "bin/python"
    if not python.is_file():
        raise ValueError("环境缺少可运行的 bin/python；普通目录 ZIP 可能未包含完整解释器")
    probe = '''import importlib.util, json, sys
result = {"python": sys.version, "executable": sys.executable}
if importlib.util.find_spec("torch") is not None:
    import torch
    result["torch"] = {"version": torch.__version__, "cuda_available": torch.cuda.is_available(), "cuda": torch.version.cuda}
print(json.dumps(result))
'''
    def run(command, timeout=120):
        return subprocess.run(["bash", "-o", "pipefail", "-c", activation_command(conda_exe, str(root), command)],
                              capture_output=True, text=True, timeout=timeout)
    result = run(shlex.quote(str(python)) + " -B -c " + shlex.quote(probe))
    print(result.stdout, end="", flush=True)
    if result.returncode:
        raise ValueError("Python／PyTorch 检查失败：" + result.stderr[-6000:])
    report = json.loads(result.stdout.strip().splitlines()[-1])
    pip_version = run(shlex.quote(str(python)) + " -m pip --version")
    if pip_version.returncode:
        report["pip"] = "警告：pip 不可用，未执行 pip check；不会自动安装"
    else:
        checked = run(shlex.quote(str(python)) + " -m pip check")
        print(checked.stdout + checked.stderr, flush=True)
        if checked.returncode:
            raise ValueError("依赖检查失败：" + (checked.stdout + checked.stderr)[-6000:])
        report["pip"] = "pip check 通过"
    return report


def environment_worker(store: Store, ident):
    job = next(j for j in store.read()["env_jobs"] if j["id"] == ident)
    target = Path(job["target"])
    stage = None

    def progress(message, **extra):
        print(tr(message), flush=True)
        def update(state):
            row = next(j for j in state["env_jobs"] if j["id"] == ident)
            row.update(progress=message, **extra)
        store.change(update)

    try:
        progress("准备环境")
        if job["operation"] == "import":
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError("目标目录已经存在，不覆盖")
            stage = Path(tempfile.mkdtemp(prefix=".auto-run-unpack-", dir=target.parent))
            progress("正在解压 ZIP")
            links = unpack_zip(job["archive"], stage)
            root = find_root(stage)
            prefix = (job["old_prefix"] if (root / "bin/conda-unpack").is_file()
                      else detect_prefix(root, job["old_prefix"]))
            mapped = []
            for link, value in links:
                if not within(link, root):
                    raise ValueError("ZIP 的环境目录之外存在链接")
                mapped.append((target / link.relative_to(root), value))
            # mkdir 独占目标名称，避免运行前检查与创建之间覆盖另一个目录。
            target.mkdir()
            (target / ".auto-run-incomplete").write_text("环境尚未检查通过\n")
            for child in root.iterdir():
                child.rename(target / child.name)
            restore_links(mapped, prefix, target)
        else:
            prefix = (job["old_prefix"] if (target / "bin/conda-unpack").is_file()
                      else detect_prefix(target, job["old_prefix"]))
        progress("修复旧路径和执行权限", old_prefix=prefix)
        backup = store.root / "backups" / f"env-{ident}"
        unpack = target / "bin/conda-unpack"
        if unpack.is_file():
            # conda-unpack 自带二进制前缀记录；通用文本替换不能抢先改写这些记录。
            # 原地修复时保留完整快照，因为专用修复器可能修改二进制文件。
            if job["operation"] == "repair":
                shutil.copytree(target, backup / "conda-unpack-original", symlinks=True)
            changed = repair_paths(target, prefix, backup, replace_text=False)
            progress("执行包内 conda-unpack")
            result = subprocess.run([str(target / "bin/python"), str(unpack)], cwd=target, timeout=300)
            if result.returncode:
                raise ValueError("conda-unpack 执行失败，请查看日志")
        else:
            changed = repair_paths(target, prefix, backup)
        progress("检查 Python、依赖和已安装的 PyTorch")
        report = check_environment(target, job["conda_exe"])
        report.update(changed_files=changed, backup=str(backup), old_prefix=prefix)
        marker = target / ".auto-run-incomplete"
        if marker.exists():
            marker.unlink()
        progress("检查通过", result=report, reason="")
        return 0
    except Exception as exc:
        progress("失败：" + str(exc), reason=str(exc))
        return 1
    finally:
        # 仅删除本次 mkdtemp 创建的解压暂存目录，不删除目标环境或用户 ZIP。
        if stage is not None and stage.parent == target.parent and stage.name.startswith(".auto-run-unpack-"):
            shutil.rmtree(stage, ignore_errors=True)
