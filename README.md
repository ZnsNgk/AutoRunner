# Auto Run：轻量单机实验队列

通过 SSH 使用的个人实验工具：后台调度器执行任务，终端面板提交任务、查看 GPU 和日志。状态保存在 **JSON** 中，不需要数据库、端口或系统服务。退出面板不会停止实验。

## 安装

运行环境：Linux、Python **3.10+**、Bash。GPU 实验需要 NVIDIA 驱动和 `nvidia-smi`；使用命名环境需要已有 Conda。程序不会安装 CUDA、训练框架或实验依赖。

将本目录复制到服务器后：

```bash
cd /你的路径/auto_run
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirement.txt
```

只有全屏面板需要 Textual，版本固定为已验证的 `6.12.0`。纯命令行提交、调度和环境操作只用标准库。如果 Ubuntu 创建虚拟环境提示缺少 `ensurepip`，先安装对应的 `python3-venv` 系统包，或使用已有的 Python 3.10+ 工具环境。工具自己的 Python 版本与实验环境的 Python 版本可以不同，例如工具用 3.12，实验用 3.9。

Windows 请在 WSL 里执行以上命令。

## 快速开始

```bash
# 在工具目录执行；日志与 stdin 都脱离 SSH 终端
setsid .venv/bin/python -u auto_run.py run > runner.log 2>&1 < /dev/null &

# 随时打开／关闭终端面板
.venv/bin/python auto_run.py ui
```

默认自动发现所有 GPU 和 Conda。也可以限制卡号或并发：

```bash
setsid .venv/bin/python -u auto_run.py run --devices 0,1 --max-running 2 \
  > runner.log 2>&1 < /dev/null &

# 只运行 CPU 任务，无需 NVIDIA 驱动
setsid .venv/bin/python -u auto_run.py run --devices none --max-running 2 \
  > runner.log 2>&1 < /dev/null &
```

同一状态目录只允许一个调度器。队列为空时调度器继续等待；调度器未启动时也能提交任务，稍后启动就会执行。

### 中文与英文

界面、帮助、系统状态提示和错误信息支持中英文，默认 `--lang auto`：明确为中文 UTF-8 locale 时显示中文；英文、`C`、非 UTF-8 或无法判断时显示英文。优先检查 `LC_ALL`，然后消息语言 `LC_MESSAGES`／`LANG`，并检查字符编码设置。

SSH 服务器无法可靠检测客户端字体是否有中文字形，因此 locale 只是保守判断依据。如果中文显示成方框，可直接切换英文，无需在服务器上安装字体：

```bash
.venv/bin/python auto_run.py --lang en ui
.venv/bin/python auto_run.py --lang zh ui
.venv/bin/python auto_run.py --lang en --help

# 对当前 SSH 会话的后续命令生效；显式 --lang zh/en 优先于它
export AUTO_RUN_LANG=en
```

`--lang` 是全局参数，放在子命令之前。不同 SSH 窗口可以使用不同语言访问同一队列；状态文件不因界面语言改变。实验本身的输出、任务名和路径保持原文，不自动翻译。调度器自己的磁盘日志使用它启动时选定的语言。

### 面板快捷键

| 按键 | 操作 |
| --- | --- |
| `N` | 新任务：名称、环境、GPU 数量及型号、工作目录、启动命令 |
| `B` | 批量提交：文本文件或粘贴多行命令 |
| `Enter` | 查看所选任务完整参数、状态、等待原因和日志命令 |
| `L` | 查看实时日志，支持暂停跟随 |
| `X` | 取消所选排队任务，或请求终止运行中的任务 |
| `E` | 发现 Conda、导入 ZIP、修复环境、查看维护进度和日志命令 |
| `Tab` / 方向键 | 切换控件、列表和标签；下拉选择器用方向键和回车 |
| `Esc` | 关闭当前弹窗 |
| `Ctrl+R` | 手动刷新 |
| `Q` | 退出面板，后台工作继续 |
| `F2` | 在详情／日志窗口发送日志命令复制请求 |
| `F3` | 在详情／日志窗口切换到普通终端，拖选复制后按回车返回 |
| `Shift+Insert` | 使用 SSH 客户端剪贴板，直接粘贴到当前文本框 |
| `Ctrl+V` / `F4` | 在可编辑文本框打开兼容粘贴模式，粘贴后按 `Ctrl+D` 填回 |

在输入框和命令编辑区中，字母按键正常输入文字；用 Tab 切换到提交按钮并按回车。较小窗口的表单可以滚动。

### 粘贴命令和路径

所有可编辑文本框都支持粘贴，包括单条／批量命令、名称、GPU 数量、目录、批量文件路径和环境工具中的路径。

**推荐：点击命令框，然后按 `Shift+Insert`。** 在 MobaXterm 中，这是客户端粘贴快捷键，会把 Windows 剪贴板中的文本直接发给服务器；批量命令可以整段粘贴。其他 SSH 客户端也可以使用它们自己的粘贴快捷键。客户端支持的括号粘贴会一次传入整段文本，避免命令中的换行被当成提交按键。[MobaXterm 官方快捷键说明](https://mobaxterm.mobatek.net/documentation.html)

若客户端没有把内容送进界面，可使用兼容入口：

1. 先点击要填写的文本框，按 `Ctrl+V` 或 `F4`。
2. 界面临时切到普通终端，此时用 `Shift+Insert` 或客户端的右键粘贴，可一次粘贴多行。
3. 按 `Ctrl+D` 确认，返回原文本框；`Esc` 或 `Ctrl+C` 取消并保留原内容。回到文本框后可以继续编辑。

此过程只收集文本，不会把粘贴内容当作 Shell 命令执行，也不会自动提交任务。后台调度和实验继续运行。兼容模式支持超过 4,096 字节的长行；批量命令的换行、引号、空格及 `#` 保留，Windows 的 CRLF 换行统一转为 LF。

命令编辑区支持多行；单条任务粘贴多条命令后，提交时会提示使用批量入口。名称、目录等单行字段可以粘贴末尾带换行的单行文本，但拒绝真正的多行内容，不会悄悄截掉后面的行。空剪贴板不会删除选区。

服务器端程序不能直接读取 Windows 剪贴板。若客户端把 `Ctrl+V` 作为按键发给服务器，本工具会打开上面的兼容入口；若客户端已把它设为本机粘贴，则直接接收粘贴内容。全屏鼠标操作可能接管右键，使用 `Shift+Insert` 无需更改客户端设置。

任务目录、批量命令文件、环境 ZIP、Conda 可执行文件和旧环境路径，都提供**手动输入＋浏览选择**。点击“浏览 / Browse”后，从下拉列表选择文件夹或文件；“进入／刷新 / Open”浏览下一级，“上级目录 / Parent”返回，最后点击“确认路径 / Confirm path”填回表单。也可直接编辑路径后确认。旧服务器的环境路径允许手动填写本机不存在的目录。

面板每 2 秒刷新。宽屏并排显示 GPU 和任务，窄屏自动改为上下布局；建议至少 60×18。刷新不会清掉正在填写的内容。任务区分为运行中、排队和历史。

**队列空闲**仅表示本工具未分配的卡，不等同于显卡完全没有外部进程。显存占用和利用率另行展示。请把分配给本工具的 GPU 实验统一通过本工具提交，或用 `--devices` 排除其他程序占用的卡。查询失败或调度器离线时，面板会显示资源未知／过期。

## 提交与执行规则

```bash
.venv/bin/python auto_run.py submit \
  --name exp01 --env torch --gpus 1 --cwd /data/project \
  --command 'python train.py --seed 1'

.venv/bin/python auto_run.py import examples/commands.txt \
  --env torch --gpus 1 --cwd /data/project

.venv/bin/python auto_run.py list
.venv/bin/python auto_run.py show 1
.venv/bin/python auto_run.py cancel 1
```

- GPU 默认 `1`；`--gpus 0` 为 CPU 任务，任务中 `CUDA_VISIBLE_DEVICES` 为空。
- 环境省略时继承**调度器启动时**的环境，不是提交命令的 SSH 窗口环境。工作目录省略时使用提交时所在目录。
- `--env` 接受 Conda 环境名，也接受已发现环境的绝对路径。同名不唯一时使用绝对路径。
- 多条任务按卡独占并行。默认并发数为 GPU 卡池大小，至少为 1；CPU 任务也占一个并发槽位。
- 调度按提交顺序扫描，暂时跳过资源不足的任务，后面的任务可以补位。持续提交小任务可能让大任务等待更久，不做复杂的资源预约。
- 需求超过卡池总数时保持排队并显示原因；单个实验失败不会停止其他任务。
- 分配的是完整物理 GPU，程序通过 GPU UUID 设置 `CUDA_VISIBLE_DEVICES`。实验里通常应使用逻辑卡号 `cuda:0`，多卡启动命令仍由你填写，例如 `torchrun --nproc_per_node=2 ...`。不管理 MIG 或 GPU 共享。
- 命令交给 Bash 执行，支持管道和组合命令，管道启用 `pipefail`。命名环境激活失败时不会继续执行实验。
- 实验命令请以前台方式运行，不要在任务内部使用 `nohup`、`setsid` 或自行脱离进程组；调度器会清理实验进程组的残留子进程。
- 提交的是你信任的本机 Shell 命令，没有容器隔离或权限隔离。

### 批量文本

每个有效行是一条**独立**任务，整批共用环境、目录、GPU 数量及型号条件，不保证逐条串行或依赖关系：

```text
# 比较三组参数
python train.py --seed 1
python train.py --seed 2
python train.py --tag 'trial#3' --seed 3
```

支持 UTF-8、UTF-8 BOM 和 Windows 换行。忽略空行及整行 `#` 注释；命令里的 `#` 保持原样，由 Bash 解释。命令中的换行和 NUL 不被接受。整个批次校验通过后一次写入 JSON，失败不会部分提交。

### 按 GPU 型号选择

与 NebulaGrid 一样，填写所需 GPU **数量**，再勾选允许使用的**型号**。界面的型号列表显示“队列空闲数／总数”，用空格勾选或鼠标点击；只统计调度器 `run --devices` 允许使用的卡。刷新和窗口缩放保留勾选，离线或监测失败时显示未知，不把旧数量当成当前数据。

```bash
# 只使用一张 RTX 4090；完整型号以面板或 nvidia-smi 输出为准
.venv/bin/python auto_run.py submit \
  --gpus 1 --gpu-type 'NVIDIA GeForce RTX 4090' \
  --cwd /data/project --command 'python train.py'

# 整批任务各需两张卡，允许从这两种型号中组合分配
.venv/bin/python auto_run.py import examples/commands.txt \
  --gpus 2 --gpu-type 'NVIDIA A100-SXM4-80GB' --gpu-type 'NVIDIA H100 80GB HBM3' \
  --cwd /data/project
```

- 不指定型号表示不限；重复 `--gpu-type` 表示这些型号均可，**不是每种型号各分配一张**。多卡任务可以混合型号；只要同型号时仅勾选一种。
- 使用完整型号匹配，只忽略大小写与空白差异，不用 `4090` 这样的简称模糊匹配。具体物理卡号由调度器按升序选择。
- 先应用全局卡池限制，再筛选型号和空闲卡。指定型号忙碌时等待，不会改用其他型号；其他可运行任务仍可补位。
- 无匹配型号或匹配卡总数不足时保持排队，在详情中显示原因。CLI 可离线提交型号条件；旧任务缺少 `gpu_types` 字段时继续按不限型号处理。
- CPU 任务不能指定型号。面板填 `0` 会清空并禁用型号选择，CLI 的冲突参数会直接报错，批量任务不会部分入队。
- 详情记录 `gpu_types`（允许型号）、`gpu_ids`（实际卡号）、`gpu_models`（与卡号逐项对应的实际型号）；历史任务也保留实际分配信息。

更新到此版本时，先正常停止旧调度器，再替换源码并重新启动，避免旧调度器忽略新增型号条件。旧 JSON 无需手动迁移；停止会中断运行中的实验，应安排好更新时机。

### 日志与 SSH 复制

每条任务分别保存 stdout 和 stderr 的合并日志，Python 默认无缓冲输出；其他程序的缓冲行为由程序自身决定。`show` 和面板详情都会给出可以直接复制的命令：

```bash
tail -n 100 -f -- '/home/你的账号/.auto_run/logs/task-1.log'
```

面板日志初次显示最近 200 行，随后持续追加，最多保留 2,000 行以限制内存；磁盘上的完整日志不会截断或自动轮转。

MobaXterm 等 SSH 客户端的拖选可能被全屏界面的鼠标操作接管，界面里的文本选中也不等于已复制到本机剪贴板。详情和日志窗口提供两种方式：

- **F2／复制日志命令**：通过终端 OSC52 协议发送完整日志命令。客户端是否允许此协议由客户端决定，因此提示是“已发送复制请求”。如果粘贴没有结果，改用 F3。
- **F3／终端复制**：临时退出全屏界面并关闭鼠标接管，将完整命令输出到普通终端，使用客户端自己的拖选复制。按回车返回原窗口；Ctrl+C 或 EOF 也返回，后台实验继续运行。复制期间面板暂停显示，返回后恢复刷新。

希望整个面板都使用客户端原生鼠标选中时，可这样启动：

```bash
.venv/bin/python auto_run.py ui --no-mouse
# 也可在普通 SSH 命令行查看参数和日志命令
.venv/bin/python auto_run.py show 1
```

`--no-mouse` 模式下使用 Tab／Shift+Tab 切换控件、方向键移动、空格勾选、回车确认；按钮及目录下拉框改用键盘操作。默认模式仍保留鼠标点击。日志命令会正确引用中文、空格和单引号路径；不要在复制时截掉换行显示的后半段。

## Conda 环境导入与修复

### 自动识别 Conda

```bash
.venv/bin/python auto_run.py env-list

# 自动发现不成功，或需要选择另一个 Conda 安装时
.venv/bin/python auto_run.py --conda-exe /你的路径/miniconda3/bin/conda env-list
```

查找顺序：`--conda-exe` → `CONDA_EXE`／`PATH` → Shell 配置的 Conda 初始化块 → 常见安装目录。支持 `~/envs/miniconda3` 等非默认位置。初始化配置只做文本解析，不执行整个 `.bashrc`。界面环境工具可显示并覆盖选择；使用另一套 Conda 时，建议以相同 `--conda-exe` 重启调度器。

### 导入 ZIP

支持从 Linux 上直接压缩 `conda/envs/<环境名>/` 得到的 ZIP，环境位于包根目录或套一层文件夹均可：

```bash
.venv/bin/python auto_run.py env-import /data/torch.zip --name torch

# 自动识别旧路径失败或有歧义时，明确填写原环境根目录
.venv/bin/python auto_run.py env-import /data/torch.zip --name torch \
  --old-prefix /home/olduser/miniconda3/envs/torch
```

默认导入到当前 Conda 配置的第一个可写环境目录。界面会预览目标路径，命令行提交后打印目标路径和维护日志命令。**已有同名环境不会被覆盖**。

导入是后台维护任务，需启动调度器；面板退出或 SSH 断开不会中止它。维护操作串行执行，不占实验 GPU 槽位；等待该环境的实验要在维护成功后才会启动。

处理步骤：安全解压 → 识别旧前缀 → 修复文本路径和执行权限 → 检查 Python、pip 和依赖 → 若已安装 PyTorch，检查其导入及 CUDA 状态。已有 `conda-unpack` 时会调用它。不会联网安装、升级或卸载包。

ZIP 中只支持普通文件、目录和能够明确映射到环境内部的链接。越界路径、外部链接和特殊设备文件会被拒绝。使用 Linux 同架构环境；不支持 Windows 环境搬到 Linux。

### 修复现有环境

```bash
.venv/bin/python auto_run.py env-repair --env torch \
  --old-prefix /home/olduser/miniconda3/envs/torch

# 查看维护状态、检查结果所在日志
.venv/bin/python auto_run.py env-list
```

修复前检查该环境没有本工具正在运行的任务；有任务时拒绝。排队后暂停向它派发新任务。修改前的文本、权限或链接备份保存在状态目录的 `backups/env-编号/`。不修复 Conda 的 base 环境。

如果已有环境带 `conda-unpack`，优先调用它，避免先改写其内部前缀记录；原地修复前会在备份目录保存完整快照，因为它可能修改二进制文件。普通目录 ZIP 只备份本工具实际修改的文件。

修复 `.so` 内的二进制路径、CUDA 驱动、系统库或平台差异不属于普通文本替换能保证完成的事情；这类问题会在实际检查失败时记录。对于不能直接搬迁的环境，建议在源机器用 `conda-pack` 重新打包。

检查结果的含义：

- Python／已安装的 PyTorch 导入失败，或 `pip check` 发现依赖问题：维护失败，该环境不接收新任务。
- pip 缺失：记录警告，跳过依赖检查，不自动安装 pip。
- PyTorch 未安装：跳过检查，不认为每个环境都必须安装它。
- CUDA 不可用：记录检测结果，不阻止纯 CPU 环境使用。

失败时保留原 ZIP、目标目录和日志，不会自动删除你的环境。如果失败发生在创建目标目录之前，可以修正参数后重新导入；如果目标目录已经创建，可使用 `env-repair` 检查和修复。若解压被终止导致目录不完整，应检查后自行清理**这个失败的目标目录**再重新导入；不要手动把维护记录改成成功。被强制中止的解压可能留下同级 `.auto-run-unpack-*` 暂存目录，确认对应操作已停止后可自行清理。

## 停止、重启与状态目录

```bash
ps aux | grep '[a]uto_run.py run'
kill -SIGTERM <PID>
```

调度器停止派发后向运行中的实验及维护进程组发送 SIGTERM；最多等待 10 秒，再终止残留进程。排队任务保留，中断任务标记 `interrupted`，不会自动重跑。恢复实验请重新提交命令。关闭面板或在面板按 Ctrl+C 只影响面板。

重启时若发现旧进程组仍存在，会拒绝启动并报告进程组 ID，先核实这些进程再清理。不要用 `kill -9` 代替正常停止；不支持接管仍在运行的孤儿实验。

默认目录：

```text
~/.auto_run/
├── state.json       # 全部任务、维护和调度器状态
├── state.lock       # 多个 CLI、面板和调度器之间的写入锁
├── runner.lock      # 单调度器锁
├── logs/            # 每条实验和环境维护的日志
└── backups/         # 环境修复前的文件备份
```

状态使用文件锁和同目录原子替换。JSON 损坏时会报错并保留原文件，不自动清空。把状态目录放在本机磁盘，避免网络共享文件系统；不要在进程运行时手动编辑 `state.json`。这是短期个人工具，历史和日志不会自动清理。

自定义目录时，**调度器、面板及命令行必须使用相同目录**。全局参数放在子命令之前：

```bash
.venv/bin/python auto_run.py --data-dir /data/my-queue run
.venv/bin/python auto_run.py --data-dir /data/my-queue ui
```

## 验证

在仓库目录运行，不需要额外测试框架：

```bash
.venv/bin/python -m unittest discover -s tests -v
```

包含 JSON 多进程并发提交、批量校验、模拟多卡独占、取消及 SIGTERM 进程组清理、重启、ZIP 路径与链接检查、文本修复备份，以及中英文选择、路径下拉浏览、手动输入、窗口缩放、表单、详情和日志交互测试。

新增验证覆盖混合 GPU 型号、非连续卡号、型号等待与补位、取消后释放、全局卡池约束、旧任务兼容及批量参数。Linux 伪终端测试检查 OSC52 完整内容、鼠标接管开关、F3 普通文本、回车／Ctrl+C／EOF 后恢复，以及复制期间实验继续写日志。界面检查包括 160×45、120×30、80×24、60×18，中英文均验证。

粘贴测试覆盖所有可编辑字段、选区替换、空剪贴板保护、单行字段的多行拒绝、CRLF、中文／引号／`#`、超过 12,000 字符的长行、整批提交，以及真实 Linux PTY 中的括号粘贴、Ctrl+V／F4 兼容入口和取消后保留原内容。

**验证边界**：伪终端确认程序正确收发协议并恢复终端模式，不代表已经验证 MobaXterm 本机剪贴板。本次尝试连接用户准备的 MobaXterm 时，电脑控制工具返回 `product policy blocks this app`，所以没有直接操作该客户端验证实际拖选与粘贴。不支持 OSC52 复制时请使用 F3 或 `ui --no-mouse`；粘贴按上面的快捷键操作。

已在 WSL Ubuntu 的 `ddltm` 账号下验证：系统 Python 3.12.3、Textual 6.12.0、自动发现非标准位置的 Conda；从真实 Conda Python 3.9.7 制作的独立小型副本完成 ZIP 解压、路径修复、`pip check`、环境激活及任务执行；RTX 4080 SUPER 完成卡号发现和 CUDA 可见卡分配检查。多卡调度通过模拟验证，没有使用多卡硬件，也未替你运行完整训练实验。

可选的真实环境搬迁验证脚本会在指定的**全新目录**制作副本，不修改源环境：

```bash
.venv/bin/python tests/smoke_wsl.py /tmp/auto-run-smoke-new
```

该脚本假设已发现的 Conda base 环境包含可复制的 Python 和 pip，适用于本次验证环境，不是用户日常使用必需步骤。

只验证本次新增的真实 GPU 型号匹配和 UUID 分配，可运行以下轻量检查；它使用临时队列，不运行训练、不修改 Conda：

```bash
.venv/bin/python tests/smoke_gpu.py
```
