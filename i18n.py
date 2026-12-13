"""界面语言：根据 locale 保守选择；服务器无法探测 SSH 客户端的字体字形。"""
from __future__ import annotations

import os
import re


def choose_language(requested="auto", environ=None):
    env = os.environ if environ is None else environ
    if requested in {"zh", "en"}:
        return requested
    configured = env.get("AUTO_RUN_LANG", "auto")
    if configured in {"zh", "en"}:
        return configured
    value = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG", "")
    normalized = value.lower().replace("-", "").replace("_", "")
    encoding = (env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG", "")).lower().replace("-", "")
    # 仅明确中文且 UTF-8 的 locale 使用中文；C、英文、空值等默认英文。
    return "zh" if normalized.startswith("zh") and "utf8" in encoding else "en"


LANGUAGE = choose_language()


def set_language(requested="auto"):
    global LANGUAGE
    LANGUAGE = choose_language(requested)
    os.environ["AUTO_RUN_LANG"] = LANGUAGE
    return LANGUAGE


# 使用中文原文作为键，避免给这个短期工具引入 gettext 编译或额外依赖。
TRANSLATIONS = {
    "终端粘贴": "Terminal paste",
    "粘贴：Shift+Insert；Ctrl+V / F4 打开终端粘贴": "Paste: Shift+Insert; Ctrl+V / F4 opens terminal paste",
    "终端粘贴：请按 Shift+Insert 或使用客户端的右键粘贴。": "Terminal paste: use Shift+Insert or your client's right-click paste.",
    "可粘贴多行；Ctrl+D 确认，Esc / Ctrl+C 取消。内容只填入文本框，不会执行。": "Multiple lines allowed. Ctrl+D confirms; Esc / Ctrl+C cancels. Text is inserted, never executed.",
    "请使用客户端的 Shift+Insert 粘贴；当前终端不支持切换粘贴模式。": "Use your client's Shift+Insert paste; this terminal cannot switch paste modes.",
    "此字段只能粘贴一行；多条命令请使用批量提交。": "This field accepts one line only; use batch submission for multiple commands.",
    "粘贴失败：": "Paste failed: ",
    "选择目录": "Choose directory", "选择文件": "Choose file", "浏览…": "Browse...",
    "路径（可直接输入，也可从下拉框选择）": "Path (type directly or choose from the list)",
    "文件夹／文件列表；选择后可进入下一级或直接确认": "Folders / files: choose, then open or confirm",
    "请选择": "Choose an entry", "进入／刷新": "Open / refresh", "上级目录": "Parent",
    "确认路径": "Confirm path", "当前目录": "This directory", "当前目录：": "Current directory: ",
    "这里不是可浏览的目录；文件可直接确认": "Not a directory to browse; files can be confirmed directly",
    "请填写或选择路径": "Enter or choose a path", "请选择有效目录": "Choose a valid directory",
    "请选择有效文件": "Choose a valid file",
    "单机实验队列": "Local experiment queue",
    "轻量单机实验队列（Linux / JSON / Textual）": "Local experiment queue (Linux / JSON / Textual)",
    "状态目录，默认 ~/.auto_run（放在子命令之前）": "State directory, default ~/.auto_run (before the subcommand)",
    "覆盖自动发现的 Conda 可执行文件": "Override the detected Conda executable",
    "启动持续调度，可用 setsid 放入后台": "Start the scheduler; use setsid to detach",
    "GPU 卡号，例如 0,1；none 表示仅运行 CPU 任务": "GPU indices, e.g. 0,1; use none for CPU only",
    "最大实验并发数，默认 GPU 数量，至少 1": "Max concurrent experiments; default GPU count, at least 1",
    "打开全屏终端面板": "Open the terminal dashboard",
    "提交单条任务": "Submit one task",
    "导入逐行命令文件": "Import one command per line",
    "任务名称": "Task name",
    "Conda 环境名或绝对路径；省略继承调度器环境": "Conda environment name or absolute path; omit to inherit runner environment",
    "工作目录，默认当前目录": "Working directory; default current directory",
    "UTF-8 文本文件，每行一个任务": "UTF-8 file, one task per line",
    "列出任务": "List tasks",
    "显示 Conda 及环境位置": "Show Conda and environment paths",
    "排队导入环境 ZIP，需要调度器运行": "Queue an environment ZIP import; requires a running scheduler",
    "排队修复已有环境，需要调度器运行": "Queue environment repair; requires a running scheduler",
    "本工具运行在 Linux；Windows 请使用 WSL。": "This tool runs on Linux. On Windows, use WSL.",
    "--max-running 必须大于 0": "--max-running must be greater than zero",
    "GPU 卡号必须非负且不能重复": "GPU indices must be non-negative and unique",
    "请先安装界面依赖：python3 -m pip install -r requirement.txt": "Install UI dependencies first: python3 -m pip install -r requirement.txt",
    "ID    状态          GPU    环境                名称": "ID    STATE         GPU    ENVIRONMENT         NAME",
    "继承": "inherited",
    "当前 Conda：": "Selected Conda: ",
    "候选：": "Candidates: ",
    "当前：": "Selected: ",
    "错误：": "Error: ",
    "排队": "Queued", "运行中": "Running", "完成": "Completed", "失败": "Failed",
    "已取消": "Cancelled", "已中断": "Interrupted", "历史": "History",
    "返回": "Back", "批量提交实验": "Submit a batch", "提交实验": "Submit experiment",
    "名称（可省略）": "Name (optional)",
    "环境（加载中；继承环境无需等待）": "Environment (loading; inherited works immediately)",
    "继承调度器环境": "Inherit runner environment",
    "GPU 数量（0 = CPU）": "GPU count (0 = CPU)",
    "关闭界面鼠标操作，使用终端原生拖选和键盘导航": "Disable UI mouse input; use terminal selection and keyboard navigation",
    "允许的完整 GPU 型号，可重复指定；省略不限型号": "Allowed full GPU model; repeat for multiple models; omit for any model",
    "GPU 型号（不选不限；多选允许混用）": "GPU models (none = any; multiple = mixing allowed)",
    "队列空闲／总数；空格勾选": "Queue free / total; Space to select",
    "未知": "Unknown",
    "GPU 型号必须是非空单行文本": "GPU model must be non-empty single-line text",
    "CPU 任务不能指定 GPU 型号": "CPU tasks cannot request GPU models",
    "卡池中无匹配 GPU 型号": "No matching GPU model in the pool",
    "匹配型号的 GPU 总数不足": "Not enough GPUs of the allowed models in the pool",
    "等待匹配型号的 GPU 空闲": "Waiting for free GPUs of the allowed models",
    "工作目录": "Working directory",
    "命令文件路径（填写文件后不再使用下方粘贴内容）": "Command file (when set, overrides pasted commands)",
    "每行一个独立实验": "One independent experiment per line",
    "启动命令（单行）": "Command (single line)",
    "提交": "Submit", "；仍可使用继承环境": "; inherited environment is still available",
    "复制日志命令": "Copy log command", "终端复制": "Terminal copy",
    "F2 复制日志命令": "F2 Copy command", "F3 终端复制": "F3 Terminal copy",
    "复制后在另一个 SSH 窗口执行；F2 无效时用 F3": "Run in another SSH window; use F3 if F2 has no effect",
    "已发送复制请求；未生效请按 F3 终端复制": "Copy request sent; use F3 terminal copy if it has no effect",
    "请使用终端拖选并复制以下完整命令：": "Select and copy the full command using your terminal:",
    "复制完成后按回车返回（Ctrl+C 也可返回）：": "Press Enter to return after copying (Ctrl+C also returns): ",
    "此终端无法切换复制模式；请使用 ui --no-mouse 或 show 命令": "Cannot suspend this terminal; use ui --no-mouse or the show command",
    "实时日志 · 最多保留 2,000 行": "Live log · up to 2,000 lines",
    "暂停跟随": "Pause follow", "继续跟随": "Resume follow",
    "环境导入与修复 · 不联网安装依赖": "Environment import / repair · no package downloads",
    "正在自动发现 Conda…": "Discovering Conda...",
    "Conda 可执行文件（留空自动发现；使用不同安装后应同步重启调度器）": "Conda executable (blank = auto; restart runner when changing installation)",
    "重新发现": "Discover again", "操作": "Operation", "导入 ZIP": "Import ZIP",
    "修复已有环境": "Repair existing environment", "已有环境（修复时选用）": "Existing environment (for repair)",
    "新环境名称（导入时使用）": "New environment name (for import)",
    "ZIP 路径（导入时使用）": "ZIP path (for import)",
    "旧环境绝对路径（可省略；检测歧义时需填写）": "Old absolute prefix (optional; required if detection is ambiguous)",
    "提交环境操作": "Queue operation", "目标目录：": "Destination: ",
    "填写有效环境名后显示目标目录": "Enter a valid name to preview the destination",
    "请填写名称或选择已有环境": "Enter a name or select an existing environment",
    "新任务": "New task", "批量": "Batch", "详情": "Details", "日志": "Logs",
    "取消": "Cancel", "环境": "Envs", "退出": "Quit", "刷新": "Refresh",
    "正在读取状态…": "Loading state...",
    "窗口较小：可用快捷键打开滚动表单；建议至少 60×18。": "Small window: use shortcuts and scroll forms. Recommended: 60x18 or larger.",
    "GPU 资源": "GPU resources", "N 提交实验 · B 批量提交 · E 导入环境": "N New experiment · B Batch · E Environments",
    "当前列表没有任务": "No task selected in this list",
    "GPU 状态未知／数据已过期": "GPU state unknown / stale",
    "● 在线": "Online", "○ 离线": "Offline",
    "调度器未运行；仍可提交任务，启动后执行。": "Runner offline. New tasks will wait until it starts.",
    "队列空闲": "Queue free", "任务 ": "Task ", "CPU 模式：未分配 GPU": "CPU mode: no GPUs assigned",
    "Conda：": "Conda: ", "读取失败：": "Read failed: ", "名称": "Name", "状态": "State", "耗时": "Elapsed",
    "状态结构不正确": "Invalid state structure", "没有有效命令": "No valid commands",
    "没有命令": "No commands", "GPU 数量必须是非负整数": "GPU count must be a non-negative integer",
    "用户取消": "Cancelled by user", "无法识别 nvidia-smi 输出": "Unrecognized nvidia-smi output",
    "nvidia-smi 查询失败": "nvidia-smi query failed",
    "环境正在等待或执行导入／修复": "Environment import / repair pending or running",
    "环境检查失败或操作中断，请先修复（E）": "Environment check failed or interrupted; repair it first (E)",
    "上次调度器异常退出": "Previous runner exited unexpectedly",
    "等待并发槽位": "Waiting for a concurrency slot", "GPU 查询失败：": "GPU query failed: ",
    "GPU 需求超过卡池总数": "GPU request exceeds the pool size", "等待空闲 GPU": "Waiting for free GPUs",
    "调度器停止": "Runner stopped", "调度器停止：任务中断，不自动重跑。": "Runner stopped: task interrupted; no automatic retry.",
    "这个数据目录已有调度器运行": "A runner is already using this data directory",
    "子进程已停止，但无法保存结束状态：": "Child processes stopped, but final state could not be saved: ",
    "未找到可用的 Conda，请指定 --conda-exe /路径/bin/conda": "No usable Conda found; set --conda-exe /path/to/bin/conda",
    "没有发现 Conda，无法激活任务环境": "Conda not found; cannot activate the task environment",
    "环境名只能含字母、数字、下划线、点、连字符，且不能为 base": "Use letters, digits, underscores, dots or hyphens for the name; base is not allowed",
    "没有可写的 Conda 环境目录": "No writable Conda environment directory",
    "未知环境操作": "Unknown environment operation",
    "旧前缀必须是 Linux 环境根目录的绝对路径，不能是 /": "Old prefix must be an absolute Linux environment path, not /",
    "同名环境已存在，不覆盖；失败的导入可使用 env-repair 检查修复": "Environment already exists; no overwrite. Use env-repair for a failed import",
    "请选择存在且有效的 ZIP 文件": "Choose an existing, valid ZIP file",
    "不对 Conda base 环境执行搬迁修复": "Relocation repair of the Conda base environment is not supported",
    "目标不是完整的 Conda 环境目录": "Target is not a complete Conda environment directory",
    "该环境已有待执行或运行中的维护操作": "This environment already has a queued or running maintenance operation",
    "该环境有正在运行的任务，不能修复": "This environment has a running task and cannot be repaired",
    "等待调度器": "Waiting for runner", "ZIP 链接内容过长": "ZIP link content is too long",
    "ZIP 应包含唯一 Linux Conda 环境（bin/ 和 conda-meta/），最多一层外包装目录": "ZIP must contain one Linux Conda environment (bin/ and conda-meta/), with at most one wrapper directory",
    "发现多个旧前缀，请填写 --old-prefix：": "Multiple old prefixes found; specify --old-prefix: ",
    "环境缺少可运行的 bin/python；普通目录 ZIP 可能未包含完整解释器": "Environment lacks a runnable bin/python; the ZIP may not include the complete interpreter",
    "Python／PyTorch 检查失败：": "Python / PyTorch check failed: ",
    "警告：pip 不可用，未执行 pip check；不会自动安装": "Warning: pip unavailable; pip check skipped; no automatic installation",
    "依赖检查失败：": "Dependency check failed: ", "pip check 通过": "pip check passed",
    "准备环境": "Preparing environment", "目标目录已经存在，不覆盖": "Destination already exists; refusing to overwrite",
    "正在解压 ZIP": "Extracting ZIP", "ZIP 的环境目录之外存在链接": "ZIP has links outside the environment directory",
    "环境尚未检查通过\n": "Environment has not passed validation\n",
    "修复旧路径和执行权限": "Repairing paths and executable permissions",
    "执行包内 conda-unpack": "Running bundled conda-unpack",
    "conda-unpack 执行失败，请查看日志": "conda-unpack failed; see the log",
    "检查 Python、依赖和已安装的 PyTorch": "Checking Python, dependencies and installed PyTorch",
    "检查通过": "Checks passed", "失败：": "Failed: ",
    "已提交：": "Submitted: ", "启动失败：": "Launch failed: ",
}

# 动态内容使用模板匹配，只翻译界面消息，不改写用户命令、任务名或磁盘路径。
TEMPLATES = {
    "已提交 {count} 条任务": "Submitted {count} task(s)",
    "任务 #{id} · {name}": "Task #{id} · {name}",
    "环境操作 #{id} 已排队，调度器会在后台处理": "Environment operation #{id} queued for the runner",
    "GPU {count} 张 · 队列空闲 {free} · 已分配 {used}": "GPUs {count} · Free {free} · Assigned {used}",
    "{online}   {counts}   运行 {running} · 排队 {queued}": "{online}   {counts}   Running {running} · Queued {queued}",
    "GPU {index} · {state}\n{name}\n显存 {used}/{total} MiB\n利用率 {util}%": "GPU {index} · {state}\n{name}\nMemory {used}/{total} MiB\nUtilization {util}%",
    "需 {count}": "Need {count}",
    "已请求取消 #{id}": "Cancellation requested for #{id}",
    "JSON 状态损坏，原文件已保留：{path} ({error})": "Invalid JSON state; original file preserved: {path} ({error})",
    "第 {line} 行包含 NUL 字符": "Line {line} contains a NUL character",
    "工作目录不存在：{path}": "Working directory does not exist: {path}",
    "第 {line} 条命令必须是非空单行，不能包含 NUL": "Command {line} must be a non-empty single line without NUL characters",
    "任务不存在：{id}": "Task not found: {id}",
    "旧进程组 {pid} 仍存在，请先检查并清理后重启": "Old process group {pid} is still alive; inspect and clean it up before restarting",
    "指定卡号不存在：{indices}": "Requested GPU indices do not exist: {indices}",
    "[{time}] 开始 {kind} #{id}\n": "[{time}] Starting {kind} #{id}\n",
    "调度器启动 PID={pid}，状态目录={path}": "Runner started PID={pid}, state directory={path}",
    "环境不存在或名称不唯一：{name}；可填写环境绝对路径": "Environment missing or ambiguous: {name}; use its absolute path",
    "Conda 初始化文件不存在：{path}": "Conda initialization file not found: {path}",
    "ZIP 存在不安全路径：{path}": "Unsafe ZIP path: {path}",
    "ZIP 有重复成员：{path}": "Duplicate ZIP member: {path}",
    "ZIP 包含不支持的特殊文件：{path}": "Unsupported special file in ZIP: {path}",
    "无效链接：{path}": "Invalid link: {path}",
    "链接指向环境外：{path} -> {value}；请检查旧前缀": "Link points outside environment: {path} -> {value}; check the old prefix",
    "链接越出环境：{path} -> {value}": "Link escapes environment: {path} -> {value}",
    "链接链越出环境：{path}": "Link chain escapes environment: {path}",
    "环境操作 #{id} 已排队，目标：{target}\n{command}": "Environment operation #{id} queued, destination: {target}\n{command}",
    "维护 #{id} {name} {state} {progress}\n  {command}": "Maintenance #{id} {name} {state} {progress}\n  {command}",
}


def compile_templates():
    patterns = []
    for source, target in TEMPLATES.items():
        parts = re.split(r"(\{\w+\})", source)
        pattern = "".join(f"(?P{part.replace('{', '<').replace('}', '>')}.*?)" if part.startswith("{") else re.escape(part) for part in parts)
        patterns.append((re.compile("^" + pattern + "$", re.S), target))
    return patterns


PATTERNS = compile_templates()


def tr(text):
    if LANGUAGE == "zh" or not isinstance(text, str):
        return text
    if text in TRANSLATIONS:
        return TRANSLATIONS[text]
    for pattern, target in PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            semantic = {"online", "counts", "state", "progress", "error"}
            return target.format(**{key: tr(value) if key in semantic else value for key, value in match.groupdict().items()})
    if "\n" in text:
        return "\n".join(tr(line) for line in text.split("\n"))
    # 只替换已知消息前后缀，不改动路径或用户名称中的中文片段。
    for source in sorted(TRANSLATIONS, key=len, reverse=True):
        if source.endswith("：") and text.startswith(source):
            return TRANSLATIONS[source] + tr(text[len(source):])
        if source.startswith("；") and text.endswith(source):
            return tr(text[:-len(source)]) + TRANSLATIONS[source]
    return text


def localized_record(record):
    result = dict(record)
    for field in ("reason", "progress"):
        if field in result:
            result[field] = tr(result[field])
    return result
