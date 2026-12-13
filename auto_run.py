#!/usr/bin/env python3
"""入口：后台调度、一次性命令和终端面板共用 JSON 状态。"""
from __future__ import annotations

from i18n import tr as _, localized_record, set_language

import argparse
import json
from pathlib import Path
import sys


def parser():
    cli = argparse.ArgumentParser(description=_("轻量单机实验队列（Linux / JSON / Textual）"))
    cli.add_argument("--data-dir", help=_("状态目录，默认 ~/.auto_run（放在子命令之前）"))
    cli.add_argument("--conda-exe", help=_("覆盖自动发现的 Conda 可执行文件"))
    cli.add_argument("--lang", choices=("auto", "zh", "en"), default="auto",
                     help="Language: auto / zh / en (or AUTO_RUN_LANG)")
    sub = cli.add_subparsers(dest="action", required=True,
                            metavar="{run,ui,submit,import,list,show,cancel,env-list,env-import,env-repair}")
    run = sub.add_parser("run", help=_("启动持续调度，可用 setsid 放入后台"))
    run.add_argument("--devices", help=_("GPU 卡号，例如 0,1；none 表示仅运行 CPU 任务"))
    run.add_argument("--max-running", type=int, help=_("最大实验并发数，默认 GPU 数量，至少 1"))
    ui = sub.add_parser("ui", help=_("打开全屏终端面板"))
    ui.add_argument("--no-mouse", action="store_true", help=_("关闭界面鼠标操作，使用终端原生拖选和键盘导航"))
    for name in ("submit", "import"):
        cmd = sub.add_parser(name, help=_("提交单条任务") if name == "submit" else _("导入逐行命令文件"))
        cmd.add_argument("--name", default="", help=_("任务名称"))
        cmd.add_argument("--env", default="", help=_("Conda 环境名或绝对路径；省略继承调度器环境"))
        cmd.add_argument("--gpus", type=int, default=1)
        cmd.add_argument("--gpu-type", action="append", default=[], help=_("允许的完整 GPU 型号，可重复指定；省略不限型号"))
        cmd.add_argument("--cwd", help=_("工作目录，默认当前目录"))
        if name == "submit":
            cmd.add_argument("--command", required=True)
        else:
            cmd.add_argument("file", help=_("UTF-8 文本文件，每行一个任务"))
    sub.add_parser("list", help=_("列出任务"))
    for name in ("show", "cancel"):
        cmd = sub.add_parser(name)
        cmd.add_argument("id", type=int)
    sub.add_parser("env-list", help=_("显示 Conda 及环境位置"))
    cmd = sub.add_parser("env-import", help=_("排队导入环境 ZIP，需要调度器运行"))
    cmd.add_argument("archive")
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--old-prefix", default="")
    cmd = sub.add_parser("env-repair", help=_("排队修复已有环境，需要调度器运行"))
    cmd.add_argument("--env", required=True)
    cmd.add_argument("--old-prefix", default="")
    internal = sub.add_parser("_env-worker", add_help=False)
    internal.add_argument("id", type=int)
    return cli


def main(argv=None):
    # 先决定语言，再构造帮助信息和导入 UI 的静态标签。
    language_parser = argparse.ArgumentParser(add_help=False)
    language_parser.add_argument("--lang", choices=("auto", "zh", "en"), default="auto")
    language, _remaining = language_parser.parse_known_args(argv)
    set_language(language.lang)
    args = parser().parse_args(argv)
    if sys.platform != "linux":
        print(_("本工具运行在 Linux；Windows 请使用 WSL。"), file=sys.stderr)
        return 2
    from queue_core import Store, Runner, submit, batch_commands, get_task, cancel, log_command
    from env_tools import conda_for_store, resolve_env, environments, queue_environment, environment_worker
    store = Store(args.data_dir)
    try:
        if args.action == "run":
            if args.max_running is not None and args.max_running < 1:
                raise ValueError(_("--max-running 必须大于 0"))
            devices = None
            if args.devices is not None:
                devices = [] if args.devices == "none" else [int(x) for x in args.devices.split(",")]
                if any(x < 0 for x in devices) or len(devices) != len(set(devices)):
                    raise ValueError(_("GPU 卡号必须非负且不能重复"))
            Runner(store, devices=devices, max_running=args.max_running, conda_exe=args.conda_exe).run()
        elif args.action == "ui":
            try:
                from terminal_ui import QueueApp
            except ModuleNotFoundError as exc:
                if exc.name == "textual":
                    raise ValueError(_("请先安装界面依赖：python3 -m pip install -r requirement.txt")) from None
                raise
            QueueApp(store, args.conda_exe).run(mouse=not args.no_mouse)
        elif args.action in {"submit", "import"}:
            env_path = resolve_env(args.env, conda_for_store(store, args.conda_exe), store) if args.env else ""
            commands = [args.command] if args.action == "submit" else batch_commands(Path(args.file).read_text(encoding="utf-8-sig"))
            tasks = submit(store, commands, name=args.name, env=args.env, env_path=env_path,
                           gpus=args.gpus, gpu_types=args.gpu_type, cwd=args.cwd)
            print(_("已提交：") + ", ".join(str(t["id"]) for t in tasks))
        elif args.action == "list":
            print(_("ID    状态          GPU    环境                名称"))
            for t in store.read()["tasks"]:
                env_label = t['env'] or _('继承')
                print(f"{t['id']:<5} {t['state']:<13} {t['gpus']:<6} {env_label:<18} {t['name']}")
        elif args.action == "show":
            task = get_task(store, args.id)
            print(json.dumps(localized_record(task), ensure_ascii=False, indent=2))
            print("\n" + log_command(task["log_path"]))
        elif args.action == "cancel":
            print(json.dumps(localized_record(cancel(store, args.id)), ensure_ascii=False, indent=2))
        elif args.action == "env-list":
            info = conda_for_store(store, args.conda_exe)
            print(_("当前 Conda：") + info["exe"])
            print(_("候选：") + ", ".join(info["candidates"]))
            for env in environments(info, store):
                print(f"{env['name']}: {env['path']}")
            for job in store.read()["env_jobs"]:
                print(_(f"维护 #{job['id']} {job['name']} {job['state']} {job['progress']}\n  {log_command(job['log_path'])}"))
        elif args.action in {"env-import", "env-repair"}:
            info = conda_for_store(store, args.conda_exe)
            item = queue_environment(store, info, operation=args.action.split("-")[1],
                                     name=args.name if args.action == "env-import" else args.env,
                                     archive=getattr(args, "archive", ""), old_prefix=args.old_prefix)
            print(_(f"环境操作 #{item['id']} 已排队，目标：{item['target']}\n{log_command(item['log_path'])}"))
        elif args.action == "_env-worker":
            return environment_worker(store, args.id)
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(_(f"错误：{exc}"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
