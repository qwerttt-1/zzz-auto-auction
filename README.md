# 绝区零自动竞拍

用于《绝区零》拍卖小游戏的 Windows 自动点击脚本，支持匹配、准备、中途继续、最终竞拍和结算。最终竞拍可分别设置大、小档加价次数，默认大档两次、小档零次。加价后的点击间隔设为 0.2 秒。出价上限为大档次数 × 大档金额 + 小档次数 × 小档金额 + 1.5 × 小档金额。

悬浮窗显示起始金额、最近五局和本次运行的总盈亏。脚本读取右上角货币余额，每局返回大厅时按余额差额更新统计。F9 暂停或继续，F10 退出。

## Windows 单文件 EXE

从 [GitHub Releases](https://github.com/qwerttt-1/zzz-auto-auction/releases/latest) 下载 Windows x64 EXE，放到可写目录后双击运行。程序内含 Python、依赖和识别模板。自动点击模式会请求管理员权限，运行日志保存在 EXE 旁边。

## Windows 便携版

将整个便携 ZIP 解压到可写目录，双击「启动拍卖.cmd」。启动器使用同目录 runtime 内的 Python 与依赖，自动点击模式会请求管理员权限。适用于 Windows 10/11 x64、简体中文游戏窗口及约 2560×1440 客户区。日志保存在启动器旁边。

源码用户可用安装了 NumPy、SciPy 和 Pillow 的 Windows x64 CPython 3.13 运行 `python build_portable.py`，在 dist 目录生成便携 ZIP。
