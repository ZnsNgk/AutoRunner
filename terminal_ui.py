"""SSH 全屏面板；所有慢操作放在线程，界面只通过共享逻辑提交任务。"""
from __future__ import annotations

from i18n import tr as _, localized_record

import asyncio
import codecs
import json
import os
from pathlib import Path
import signal
import sys
import termios
import time

from rich.text import Text
from textual import events, on
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Log, Select, SelectionList, Static, TabbedContent, TabPane, TextArea

from queue_core import ACTIVE, batch_commands, cancel, get_task, log_command, normalize_gpu_model, submit
from env_tools import conda_for_store, environments, import_destination, queue_environment, resolve_env


LABELS = {"queued": _("排队"), "running": _("运行中"), "succeeded": _("完成"), "failed": _("失败"),
          "cancelled": _("已取消"), "interrupted": _("已中断")}
COLORS = {"queued": "yellow", "running": "cyan", "succeeded": "green", "failed": "red",
          "cancelled": "dim", "interrupted": "magenta"}


def state_text(value):
    return Text(LABELS.get(value, value), style=COLORS.get(value, "white"))


def duration(task):
    if not task.get("started_at"):
        return "—"
    seconds = int((task.get("finished_at") or time.time()) - task["started_at"])
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def normalize_paste(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_terminal_paste():
    """普通终端只收集文本；不执行命令，不使用有 4096 字节行限制的 canonical 输入。"""
    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    attrs = termios.tcgetattr(fd)
    attrs[0] &= ~(termios.ICRNL | termios.INLCR | termios.IGNCR)
    attrs[3] &= ~(termios.ICANON | termios.ECHO)
    attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 1, 0
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    data = bytearray()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        print("\n" + _("终端粘贴：请按 Shift+Insert 或使用客户端的右键粘贴。"), flush=True)
        print(_("可粘贴多行；Ctrl+D 确认，Esc / Ctrl+C 取消。内容只填入文本框，不会执行。"), flush=True)
        # suspend 已关闭括号粘贴和鼠标接管。此时客户端直接发送剪贴板文本。
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                return None
            for index, value in enumerate(chunk):
                if value in (3, 4, 27):
                    data.extend(chunk[:index])
                    return data.decode("utf-8", errors="replace") if value == 4 else None
            data.extend(chunk)
            visible = decoder.decode(chunk)
            # 预览不可解释剪贴板里的控制序列；原文本由表单的正常校验处理。
            print("".join(c if c.isprintable() or c in "\n\r\t" else "?" for c in visible), end="", flush=True)
    except KeyboardInterrupt:
        return None
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, original)
        signal.signal(signal.SIGINT, previous)


PASTE_BINDINGS = [Binding("ctrl+v,f4,shift+insert", "terminal_paste", _("终端粘贴"), show=False)]


class EditablePaste:
    """SSH 无法直接读取客户端剪贴板；快捷键提供关闭鼠标接管的兼容入口。"""
    def action_terminal_paste(self):
        if getattr(self, "read_only", False) or self.disabled:
            return
        text = None
        try:
            with self.app.suspend():
                # 在 suspend 内处理异常，保证 Textual 6.12 能正常恢复终端。
                try:
                    text = read_terminal_paste()
                except (OSError, EOFError, KeyboardInterrupt) as exc:
                    error = str(exc)
                else:
                    error = ""
            if error:
                self.app.notify(_("粘贴失败：") + error, severity="error")
            elif text:
                self.post_message(events.Paste(text))
        except SuspendNotSupported:
            self.app.notify(_("请使用客户端的 Shift+Insert 粘贴；当前终端不支持切换粘贴模式。"), severity="warning")


class PasteInput(EditablePaste, Input):
    BINDINGS = PASTE_BINDINGS

    def _on_paste(self, event):
        event.stop()
        event.prevent_default()
        text = normalize_paste(event.text).rstrip("\n")
        if "\n" in text:
            self.app.notify(_("此字段只能粘贴一行；多条命令请使用批量提交。"), severity="warning")
            return
        # 空剪贴板不应删除选中的已有内容。
        if text:
            super()._on_paste(events.Paste(text))


class PasteTextArea(EditablePaste, TextArea):
    BINDINGS = PASTE_BINDINGS

    async def _on_paste(self, event):
        event.stop()
        event.prevent_default()
        if event.text and not self.read_only:
            await super()._on_paste(events.Paste(normalize_paste(event.text)))


class Dialog(ModalScreen):
    BINDINGS = [("escape", "dismiss", _("返回"))]
    DEFAULT_CSS = """
    Dialog { align: center middle; background: $background 70%; }
    Dialog > Vertical { width: 90%; max-width: 100; height: 90%; border: round $accent; background: $surface; padding: 1 2; }
    Dialog Label { margin-top: 1; }
    Dialog Input, Dialog Select { width: 100%; }
    Dialog TextArea { height: 8; min-height: 5; }
    Dialog .buttons { height: 3; margin-top: 1; }
    Dialog .buttons Button { margin-right: 1; }
    Dialog .error { color: $error; height: auto; }
    Dialog .title { text-style: bold; color: $accent; height: auto; }
    Dialog .paste-hint { height: auto; color: $text-muted; }
    """


class PathPicker(Dialog):
    """小型文件／目录下拉浏览器；确认的结果仍是一个普通绝对路径。"""
    def __init__(self, value="", mode="directory", allow_missing=False):
        super().__init__()
        self.initial = value
        self.mode = mode
        self.allow_missing = allow_missing

    def compose(self):
        with Vertical():
            yield Static(_("选择目录") if self.mode == "directory" else _("选择文件"), classes="title")
            with VerticalScroll():
                yield Label(_("路径（可直接输入，也可从下拉框选择）"))
                yield PasteInput(self.initial or os.getcwd(), id="picker-path")
                yield Static(_("粘贴：Shift+Insert；Ctrl+V / F4 打开终端粘贴"), classes="paste-hint")
                yield Static("", id="picker-directory", markup=False)
                yield Label(_("文件夹／文件列表；选择后可进入下一级或直接确认"))
                yield Select([], id="picker-entries", prompt=_("请选择"))
                with Horizontal(classes="buttons"):
                    yield Button(_("进入／刷新"), id="picker-open")
                    yield Button(_("上级目录"), id="picker-parent")
                yield Static("", id="picker-error", classes="error", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(_("确认路径"), id="picker-confirm", variant="primary")
                yield Button(_("返回"), id="picker-close")

    async def on_mount(self):
        path = Path(self.initial or os.getcwd()).expanduser().absolute()
        folder = path if path.is_dir() else path.parent
        while not folder.is_dir() and folder != folder.parent:
            folder = folder.parent
        await self.list_directory(folder)

    async def list_directory(self, folder):
        try:
            def listing():
                children = sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
                return [(_("当前目录"), str(folder)), (_("上级目录") + " ..", str(folder.parent))] + [
                    (("[D] " if p.is_dir() else "[F] ") + p.name, str(p))
                    for p in children if p.is_dir() or self.mode == "file"]
            options = await asyncio.to_thread(listing)
            self.folder = folder
            self.query_one("#picker-entries", Select).set_options(options)
            self.query_one("#picker-directory", Static).update(_("当前目录：") + str(folder))
            self.query_one("#picker-error", Static).update("")
        except OSError as exc:
            self.query_one("#picker-error", Static).update(str(exc))

    @on(Select.Changed, "#picker-entries")
    def choose(self, event):
        if isinstance(event.value, str):
            self.query_one("#picker-path", Input).value = event.value

    @on(Button.Pressed, "#picker-open")
    @on(Input.Submitted, "#picker-path")
    async def open_directory(self):
        path = Path(self.query_one("#picker-path", Input).value).expanduser().absolute()
        if path.is_dir():
            await self.list_directory(path)
        else:
            self.query_one("#picker-error", Static).update(_("这里不是可浏览的目录；文件可直接确认"))

    @on(Button.Pressed, "#picker-parent")
    async def parent_directory(self):
        folder = getattr(self, "folder", Path.cwd()).parent
        self.query_one("#picker-path", Input).value = str(folder)
        await self.list_directory(folder)

    @on(Button.Pressed, "#picker-confirm")
    def confirm_path(self):
        value = self.query_one("#picker-path", Input).value.strip()
        if not value:
            self.query_one("#picker-error", Static).update(_("请填写或选择路径"))
            return
        path = Path(value).expanduser().absolute()
        valid = path.is_dir() if self.mode == "directory" else path.is_file()
        if not valid and not (self.allow_missing and not path.exists()):
            self.query_one("#picker-error", Static).update(_("请选择有效目录") if self.mode == "directory" else _("请选择有效文件"))
            return
        self.dismiss(str(path))

    @on(Button.Pressed, "#picker-close")
    def close_picker(self):
        self.dismiss(None)


class PathField(Horizontal):
    DEFAULT_CSS = """
    PathField { height: 3; }
    PathField Input { width: 1fr; }
    PathField Button { min-width: 8; width: auto; margin-left: 1; }
    """

    def __init__(self, value="", *, input_id, mode="directory", allow_missing=False, placeholder=""):
        super().__init__()
        self.initial, self.input_id = value, input_id
        self.mode, self.allow_missing, self.hint = mode, allow_missing, placeholder

    def compose(self):
        yield PasteInput(self.initial, id=self.input_id, placeholder=self.hint)
        yield Button(_("浏览…"), classes="browse-path")

    @on(Button.Pressed, ".browse-path")
    def browse(self, event):
        event.stop()
        field = self.query_one(Input)
        def selected(value):
            if value is not None:
                field.value = value
                field.focus()
        self.app.push_screen(PathPicker(field.value, self.mode, self.allow_missing), selected)


class TaskForm(Dialog):
    DEFAULT_CSS = """
    TaskForm #task-gpu-types { height: auto; min-height: 3; max-height: 8; }
    TaskForm #gpu-picker-status { height: auto; color: $text-muted; }
    """

    def __init__(self, batch=False):
        super().__init__()
        self.batch = batch
        self.gpu_labels = {}
        self.gpu_option_keys = []

    def compose(self):
        with Vertical():
            yield Static(_("批量提交实验") if self.batch else _("提交实验"), classes="title")
            with VerticalScroll():
                yield Label(_("名称（可省略）"))
                yield PasteInput(id="task-name")
                yield Label(_("环境（加载中；继承环境无需等待）"))
                yield Select([(_("继承调度器环境"), "")], value="", allow_blank=False, id="task-env")
                yield Label(_("GPU 数量（0 = CPU）"))
                yield PasteInput("1", id="task-gpus", type="integer")
                yield Label(_("GPU 型号（不选不限；多选允许混用）"))
                yield SelectionList(id="task-gpu-types")
                yield Static("", id="gpu-picker-status", markup=False)
                yield Label(_("工作目录"))
                yield PathField(os.getcwd(), input_id="task-cwd")
                if self.batch:
                    yield Label(_("命令文件路径（填写文件后不再使用下方粘贴内容）"))
                    yield PathField(input_id="batch-file", mode="file", placeholder="/data/commands.txt")
                yield Label(_("每行一个独立实验") if self.batch else _("启动命令（单行）"))
                yield PasteTextArea(id="task-command", soft_wrap=True)
                yield Static(_("粘贴：Shift+Insert；Ctrl+V / F4 打开终端粘贴"), classes="paste-hint")
                yield Static("", id="form-error", classes="error", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(_("提交"), variant="primary", id="submit-task")
                yield Button(_("返回"), id="close")

    def on_mount(self):
        self.run_worker(self.load_envs())
        self.update_gpu_options(self.app.snapshot)

    def update_gpu_options(self, snapshot):
        picker = self.query_one("#task-gpu-types", SelectionList)
        scheduler = (snapshot or {}).get("scheduler", {})
        known = (scheduler.get("online", False) and time.time() - scheduler.get("heartbeat", 0) < 12
                 and not scheduler.get("gpu_error"))
        occupied = {g for t in (snapshot or {}).get("tasks", []) if t["state"] == "running" for g in t["gpu_ids"]}
        counts, labels = {}, {}
        for card in scheduler.get("gpus", []):
            key = normalize_gpu_model(card["name"])
            labels[key] = card["name"]
            total, free = counts.get(key, (0, 0))
            counts[key] = (total + 1, free + (card["index"] not in occupied))
        selected = set(picker.selected)
        # 离线保留已发现型号；在线移除失效选项时仍保留用户已勾选的条件。
        for key, label in self.gpu_labels.items():
            if not known or key in selected:
                labels.setdefault(key, label)
        keys = sorted(labels)
        prompts = []
        for key in keys:
            total, free = counts.get(key, (0, 0))
            suffix = f"{free}/{total}" if known else _("未知")
            prompts.append(Text(f"{labels[key]} · {suffix}"))
        if keys != self.gpu_option_keys:
            highlighted = self.gpu_option_keys[picker.highlighted] if picker.highlighted is not None and self.gpu_option_keys else None
            scroll = picker.scroll_y
            picker.clear_options()
            picker.add_options([(prompt, key, key in selected) for key, prompt in zip(keys, prompts)])
            if highlighted in keys:
                picker.highlighted = keys.index(highlighted)
            picker.scroll_to(y=scroll, animate=False, force=True)
            self.gpu_option_keys = keys
        else:
            for index, prompt in enumerate(prompts):
                picker.replace_option_prompt_at_index(index, prompt)
        self.gpu_labels = labels
        status = _("队列空闲／总数；空格勾选") if known else _("GPU 状态未知／数据已过期")
        if scheduler.get("gpu_error"):
            status += " · " + _(scheduler["gpu_error"])
        self.query_one("#gpu-picker-status", Static).update(status)
        self.update_cpu_mode()

    @on(Input.Changed, "#task-gpus")
    def update_cpu_mode(self):
        picker = self.query_one("#task-gpu-types", SelectionList)
        try:
            cpu = int(self.query_one("#task-gpus", Input).value) == 0
        except ValueError:
            cpu = False
        picker.disabled = cpu
        if cpu:
            picker.deselect_all()

    async def load_envs(self):
        try:
            info = await self.app.get_conda()
            options = [(_("继承调度器环境"), "")] + [(e["name"] + " · " + e["path"], e["path"]) for e in environments(info, self.app.store)]
            self.query_one("#task-env", Select).set_options(options)
            self.query_one("#task-env", Select).value = ""
        except Exception as exc:
            self.query_one("#form-error", Static).update(_(str(exc)) + _("；仍可使用继承环境"))

    @on(Button.Pressed, "#close")
    def close(self):
        self.dismiss()

    @on(Button.Pressed, "#submit-task")
    async def save(self):
        button = self.query_one("#submit-task", Button)
        button.disabled = True
        try:
            commands = self.query_one("#task-command", TextArea).text
            if self.batch:
                file = self.query_one("#batch-file", Input).value.strip()
                if file:
                    commands = await asyncio.to_thread(Path(file).expanduser().read_text, encoding="utf-8-sig")
                commands = batch_commands(commands)
            else:
                commands = [commands.strip()]
            env_path = self.query_one("#task-env", Select).value or ""
            tasks = await asyncio.to_thread(submit, self.app.store, commands,
                name=self.query_one("#task-name", Input).value.strip(), env=Path(env_path).name if env_path else "",
                env_path=env_path, gpus=int(self.query_one("#task-gpus", Input).value),
                gpu_types=[self.gpu_labels[key] for key in self.query_one("#task-gpu-types", SelectionList).selected],
                cwd=self.query_one("#task-cwd", Input).value)
            self.app.notify(_(f"已提交 {len(tasks)} 条任务"))
            self.dismiss()
        except Exception as exc:
            self.query_one("#form-error", Static).update(_(str(exc)))
            button.disabled = False


class LogDialog(Dialog):
    BINDINGS = [Binding("escape", "dismiss", _("返回")),
                Binding("f2", "copy_log_command", _("复制日志命令"), priority=True),
                Binding("f3", "terminal_copy", _("终端复制"), priority=True)]
    DEFAULT_CSS = """
    LogDialog > Vertical { width: 96%; height: 96%; padding: 0 1; }
    LogDialog #tail-command { height: 2; min-height: 2; border: none; }
    LogDialog .copy-buttons { height: 3; }
    LogDialog .copy-buttons Button { width: 1fr; min-width: 0; }
    LogDialog #details, LogDialog #log-content { min-height: 2; }
    LogDialog .copy-hint { height: auto; }
    LogDialog .buttons { margin-top: 0; }
    """

    def log_controls(self):
        yield Static(_("复制后在另一个 SSH 窗口执行；F2 无效时用 F3"), classes="copy-hint")
        yield TextArea(log_command(self.log_path), read_only=True, soft_wrap=False, id="tail-command")
        with Horizontal(classes="copy-buttons"):
            yield Button(_("F2 复制日志命令"), id="copy-log-command")
            yield Button(_("F3 终端复制"), id="terminal-copy")

    @on(Button.Pressed, "#copy-log-command")
    def action_copy_log_command(self):
        self.app.copy_to_clipboard(log_command(self.log_path))
        self.app.notify(_("已发送复制请求；未生效请按 F3 终端复制"))

    @on(Button.Pressed, "#terminal-copy")
    def action_terminal_copy(self):
        try:
            with self.app.suspend():
                # 仅暂停面板；独立调度器继续运行。异常必须在 with 内处理，
                # Textual 6.12 的 suspend 在异常穿出时不会恢复终端模式。
                previous = signal.signal(signal.SIGINT, signal.default_int_handler)
                try:
                    print("\n" + _("请使用终端拖选并复制以下完整命令："), flush=True)
                    print(log_command(self.log_path), flush=True)
                    input(_("复制完成后按回车返回（Ctrl+C 也可返回）："))
                except (KeyboardInterrupt, EOFError, OSError):
                    pass
                finally:
                    signal.signal(signal.SIGINT, previous)
        except SuspendNotSupported:
            self.app.notify(_("此终端无法切换复制模式；请使用 ui --no-mouse 或 show 命令"), severity="warning")


class Detail(LogDialog):
    def __init__(self, task):
        super().__init__()
        self.record = task
        self.log_path = task["log_path"]

    def compose(self):
        t = self.record
        with Vertical():
            yield Static(_(f"任务 #{t['id']} · {t['name']}"), classes="title", markup=False)
            yield TextArea(json.dumps(localized_record(t), ensure_ascii=False, indent=2), read_only=True, id="details")
            yield from self.log_controls()
            yield Button(_("返回"), id="close")

    @on(Button.Pressed, "#close")
    def close(self):
        self.dismiss()


class LogView(LogDialog):
    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        self.log_path = path
        self.read_offset = 0
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.follow = True

    def compose(self):
        with Vertical():
            yield Static(_("实时日志 · 最多保留 2,000 行"), classes="title")
            yield Log(id="log-content", max_lines=2000, auto_scroll=True, highlight=False)
            yield from self.log_controls()
            with Horizontal(classes="buttons"):
                yield Button(_("暂停跟随"), id="pause")
                yield Button(_("返回"), id="close")

    def on_mount(self):
        self.read_log(initial=True)
        self.set_interval(1, self.read_log)

    def read_log(self, initial=False):
        if not self.path.exists():
            return
        # 只读文件末尾或本轮增量，避免大日志卡死 UI。
        size = self.path.stat().st_size
        if initial or size < self.read_offset:
            self.read_offset = max(0, size - 256 * 1024)
            self.decoder.reset()
            self.query_one("#log-content", Log).clear()
        with self.path.open("rb") as stream:
            stream.seek(self.read_offset)
            raw = stream.read(256 * 1024)
            self.read_offset = stream.tell()
        text = self.decoder.decode(raw)
        if initial:
            text = "".join(text.splitlines(keepends=True)[-200:])
        log = self.query_one("#log-content", Log)
        log.auto_scroll = self.follow
        log.write(text)

    @on(Button.Pressed, "#pause")
    def pause(self):
        self.follow = not self.follow
        self.query_one("#pause", Button).label = _("暂停跟随") if self.follow else _("继续跟随")

    @on(Button.Pressed, "#close")
    def close(self):
        self.dismiss()


class EnvironmentForm(Dialog):
    def __init__(self):
        super().__init__()
        self.info = None

    def compose(self):
        with Vertical():
            yield Static(_("环境导入与修复 · 不联网安装依赖"), classes="title")
            with VerticalScroll():
                yield Static(_("正在自动发现 Conda…"), id="conda-info", markup=False)
                yield Label(_("Conda 可执行文件（留空自动发现；使用不同安装后应同步重启调度器）"))
                yield PathField(self.app.conda_exe or "", input_id="conda-override", mode="file")
                yield Button(_("重新发现"), id="discover")
                yield Label(_("操作"))
                yield Select([(_("导入 ZIP"), "import"), (_("修复已有环境"), "repair")], value="import", allow_blank=False, id="env-operation")
                yield Label(_("已有环境（修复时选用）"))
                yield Select([], id="existing-env")
                yield Label(_("新环境名称（导入时使用）"))
                yield PasteInput(id="new-env-name")
                yield Label(_("ZIP 路径（导入时使用）"))
                yield PathField(input_id="archive-path", mode="file")
                yield Label(_("旧环境绝对路径（可省略；检测歧义时需填写）"))
                yield PathField(input_id="old-prefix", allow_missing=True)
                yield Static(_("粘贴：Shift+Insert；Ctrl+V / F4 打开终端粘贴"), classes="paste-hint")
                yield Static("", id="destination", markup=False)
                yield Static("", id="env-error", classes="error", markup=False)
                yield Static("", id="env-jobs", markup=False)
            with Horizontal(classes="buttons"):
                yield Button(_("提交环境操作"), variant="primary", id="queue-env", disabled=True)
                yield Button(_("返回"), id="close")

    def on_mount(self):
        self.run_worker(self.discover())
        self.set_interval(2, self.show_jobs)
        self.show_jobs()

    @on(Button.Pressed, "#discover")
    async def discover(self):
        self.query_one("#queue-env", Button).disabled = True
        try:
            explicit = self.query_one("#conda-override", Input).value.strip() or None
            self.info = await asyncio.to_thread(conda_for_store, self.app.store, explicit)
            self.app.conda_info = self.info
            self.app.conda_exe = explicit
            self.query_one("#conda-info", Static).update(_("当前：") + self.info["exe"] + _("\n候选：") + ", ".join(self.info["candidates"]))
            self.query_one("#existing-env", Select).set_options([(e["name"] + " · " + e["path"], e["path"]) for e in environments(self.info, self.app.store)])
            self.query_one("#env-error", Static).update("")
            self.query_one("#queue-env", Button).disabled = False
        except Exception as exc:
            self.info = None
            self.query_one("#env-error", Static).update(_(str(exc)))

    @on(Input.Changed, "#new-env-name")
    def preview(self):
        if self.info:
            try:
                target = import_destination(self.info, self.query_one("#new-env-name", Input).value.strip())
                self.query_one("#destination", Static).update(_("目标目录：") + target)
            except ValueError:
                self.query_one("#destination", Static).update(_("填写有效环境名后显示目标目录"))

    def show_jobs(self):
        try:
            jobs = self.app.store.read()["env_jobs"][-8:]
            self.query_one("#env-jobs", Static).update("\n\n".join(
                f"#{j['id']} {j['name']} · {LABELS.get(j['state'], j['state'])}\n{_(j['progress'])}\n{log_command(j['log_path'])}" for j in jobs))
        except (OSError, ValueError) as exc:
            self.query_one("#env-error", Static).update(_(str(exc)))

    @on(Button.Pressed, "#queue-env")
    async def queue(self):
        button = self.query_one("#queue-env", Button)
        button.disabled = True
        try:
            op = self.query_one("#env-operation", Select).value
            name = self.query_one("#new-env-name", Input).value.strip() if op == "import" else self.query_one("#existing-env", Select).value
            if not isinstance(name, str) or not name:
                raise ValueError(_("请填写名称或选择已有环境"))
            job = await asyncio.to_thread(queue_environment, self.app.store, self.info, operation=op,
                name=name, archive=self.query_one("#archive-path", Input).value,
                old_prefix=self.query_one("#old-prefix", Input).value.strip())
            self.query_one("#env-error", Static).update("")
            self.app.notify(_(f"环境操作 #{job['id']} 已排队，调度器会在后台处理"))
            self.show_jobs()
        except Exception as exc:
            self.query_one("#env-error", Static).update(_(str(exc)))
        finally:
            button.disabled = False

    @on(Button.Pressed, "#close")
    def close(self):
        self.dismiss()


class QueueApp(App):
    TITLE = "Auto Run"
    SUB_TITLE = _("单机实验队列")
    CSS = """
    Screen { background: #101822; }
    Header { background: #172637; }
    #summary { height: auto; min-height: 3; padding: 1 2; background: #172637; color: #d9ecf5; }
    #small { display: none; height: auto; color: $warning; }
    #body { height: 1fr; layout: horizontal; }
    #resources { width: 34; border: round #31536b; padding: 0 1; }
    #tasks-panel { width: 1fr; border: round #31536b; }
    #resources .title { color: #72d7e5; text-style: bold; height: 2; }
    #gpu-summary { height: auto; }
    DataTable { height: 1fr; }
    #task-tabs { height: 1fr; }
    #context { height: 3; color: $text-muted; padding: 0 1; }
    Screen.narrow #body { layout: vertical; }
    Screen.narrow #resources { width: 100%; height: 7; }
    Screen.narrow #tasks-panel { width: 100%; height: 1fr; }
    Screen.tiny #small { display: block; }
    Screen.tiny #resources { display: none; }
    Screen.tiny #summary { min-height: 1; padding: 0 1; }
    #details { height: 1fr; }
    #log-content { height: 1fr; }
    """
    BINDINGS = [Binding("n", "new_task", _("新任务")), Binding("b", "batch", _("批量")),
                Binding("enter", "details", _("详情")), Binding("l", "logs", _("日志")),
                Binding("x", "cancel_task", _("取消")), Binding("e", "environments", _("环境")),
                Binding("q", "quit", _("退出")), Binding("ctrl+r", "refresh", _("刷新"), show=False)]

    def __init__(self, store, conda_exe=None):
        super().__init__()
        self.store = store
        self.conda_exe = conda_exe
        self.conda_info = None
        self.snapshot = None
        self.refreshing = False
        self.table_ids = {}

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(_("正在读取状态…"), id="summary", markup=False)
        yield Static(_("窗口较小：可用快捷键打开滚动表单；建议至少 60×18。"), id="small")
        with Horizontal(id="body"):
            with VerticalScroll(id="resources"):
                yield Static(_("GPU 资源"), classes="title")
                yield Static("", id="gpu-summary", markup=False)
            with Vertical(id="tasks-panel"):
                with TabbedContent(id="task-tabs"):
                    for ident, label in (("running", _("运行中")), ("queued", _("排队")), ("history", _("历史"))):
                        with TabPane(label, id=ident):
                            yield DataTable(id=f"table-{ident}", cursor_type="row", zebra_stripes=True)
                yield Static(_("N 提交实验 · B 批量提交 · E 导入环境"), id="context", markup=False)
        yield Footer()

    def on_mount(self):
        for ident in ("running", "queued", "history"):
            self.query_one(f"#table-{ident}", DataTable).add_columns("ID", _("名称"), _("状态"), _("环境"), "GPU", _("耗时"))
        self.on_resize()
        self.set_interval(2, self.refresh_state)
        self.run_worker(self.refresh_state())

    def on_resize(self, event=None):
        # 保留基础 screen 引用；弹窗打开时不能把布局 class 加到弹窗上。
        base = self.screen_stack[0]
        size = event.size if event is not None else self.size
        base.set_class(size.width < 120, "narrow")
        base.set_class(size.width < 60 or size.height < 18, "tiny")

    async def get_conda(self):
        if self.conda_info is None:
            self.conda_info = await asyncio.to_thread(conda_for_store, self.store, self.conda_exe)
        return self.conda_info

    def check_action(self, action, parameters):
        if action in {"new_task", "batch", "environments", "details", "logs", "cancel_task", "quit"}:
            return len(self.screen_stack) == 1
        return True

    def selected(self):
        base = self.screen_stack[0]
        active = base.query_one("#task-tabs", TabbedContent).active
        table = base.query_one(f"#table-{active}", DataTable)
        if not table.row_count:
            raise ValueError(_("当前列表没有任务"))
        row = table.get_row_at(table.cursor_row)
        return get_task(self.store, int(row[0]))

    async def refresh_state(self):
        if self.refreshing:
            return
        self.refreshing = True
        base = self.screen_stack[0]
        try:
            state = await asyncio.to_thread(self.store.read)
            self.snapshot = state
            for screen in self.screen_stack:
                if isinstance(screen, TaskForm):
                    screen.update_gpu_options(state)
            scheduler = state["scheduler"]
            online = scheduler.get("online", False) and time.time() - scheduler.get("heartbeat", 0) < 12
            running = [t for t in state["tasks"] if t["state"] == "running"]
            queued = [t for t in state["tasks"] if t["state"] == "queued"]
            used = {g for t in running for g in t["gpu_ids"]}
            cards = scheduler.get("gpus", [])
            known = online and not scheduler.get("gpu_error")
            counts = _(f"GPU {len(cards)} 张 · 队列空闲 {sum(c['index'] not in used for c in cards)} · 已分配 {len(used)}") if known else _("GPU 状态未知／数据已过期")
            base.query_one("#summary", Static).update(_(f"{'● 在线' if online else '○ 离线'}   {counts}   运行 {len(running)} · 排队 {len(queued)}"))
            lines = []
            if not known:
                lines.append(_(scheduler.get("gpu_error", "")) or _("调度器未运行；仍可提交任务，启动后执行。"))
            else:
                for card in cards:
                    ids = [str(t["id"]) for t in running if card["index"] in t["gpu_ids"]]
                    allocation = (_("任务 ") + ','.join(ids)) if ids else _("队列空闲")
                    lines.append(_(f"GPU {card['index']} · {allocation}\n{card['name']}\n显存 {card['used']}/{card['total']} MiB\n利用率 {card['util']}%"))
                if not cards:
                    lines.append(_("CPU 模式：未分配 GPU"))
            if scheduler.get("conda_error"):
                lines.append(_("Conda：") + _(scheduler["conda_error"]))
            base.query_one("#gpu-summary", Static).update("\n\n".join(lines))
            for ident in ("running", "queued", "history"):
                tasks = [t for t in state["tasks"] if t["state"] == ident] if ident != "history" else [t for t in reversed(state["tasks"]) if t["state"] not in ACTIVE]
                table = base.query_one(f"#table-{ident}", DataTable)
                keys = [str(t["id"]) for t in tasks]
                previous = self.table_ids.get(ident, [])
                if keys != previous:
                    selected = str(table.get_row_at(table.cursor_row)[0]) if table.row_count else None
                    scroll = table.scroll_y
                    table.clear()
                    for t in tasks:
                        table.add_row(*self.row(t), key=str(t["id"]))
                    if selected in keys:
                        table.move_cursor(row=keys.index(selected), animate=False, scroll=False)
                    table.scroll_to(y=scroll, animate=False, force=True)
                    self.table_ids[ident] = keys
                else:
                    columns = list(table.columns)
                    for task in tasks:
                        for column, value in zip(columns, self.row(task)):
                            table.update_cell(str(task["id"]), column, value)
        except Exception as exc:
            self.snapshot = None
            for screen in self.screen_stack:
                if isinstance(screen, TaskForm):
                    screen.update_gpu_options(None)
            base.query_one("#summary", Static).update(_("读取失败：") + _(str(exc)))
            base.query_one("#gpu-summary", Static).update(_("GPU 状态未知／数据已过期"))
        finally:
            self.refreshing = False

    @staticmethod
    def row(t):
        gpu = ",".join(map(str, t["gpu_ids"])) if t["gpu_ids"] else _(f"需 {t['gpus']}")
        models = t.get("gpu_models") if t["gpu_ids"] else t.get("gpu_types")
        if models:
            gpu += " · " + ", ".join(dict.fromkeys(models))
        return (str(t["id"]), Text(t["name"]), state_text(t["state"]), Text(t["env"] or _("继承")), gpu, duration(t))

    def action_new_task(self):
        self.push_screen(TaskForm())

    def action_batch(self):
        self.push_screen(TaskForm(batch=True))

    def action_environments(self):
        self.push_screen(EnvironmentForm())

    def action_details(self):
        try:
            self.push_screen(Detail(self.selected()))
        except ValueError as exc:
            self.notify(_(str(exc)))

    @on(DataTable.RowSelected)
    def row_selected(self, event):
        if len(self.screen_stack) == 1:
            self.action_details()

    def action_logs(self):
        try:
            self.push_screen(LogView(self.selected()["log_path"]))
        except ValueError as exc:
            self.notify(_(str(exc)))

    async def action_cancel_task(self):
        try:
            task = self.selected()
            await asyncio.to_thread(cancel, self.store, task["id"])
            self.notify(_(f"已请求取消 #{task['id']}"))
            await self.refresh_state()
        except ValueError as exc:
            self.notify(_(str(exc)))

    async def action_refresh(self):
        await self.refresh_state()
