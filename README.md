# 绝区零自动竞拍

用于《绝区零》拍卖小游戏的 Windows 自动点击脚本，支持匹配、准备、中途继续、最终竞拍和结算。最终竞拍可分别设置大、小档加价次数，默认大档两次、小档零次。加价后的点击间隔设为 0.2 秒。出价上限为大档次数 × 大档金额 + 小档次数 × 小档金额 + 1.5 × 小档金额。

悬浮窗显示起始金额、最近五局和本次运行的总盈亏。脚本读取右上角货币余额，每局返回大厅时按余额差额更新统计。F9 暂停或继续，F10 退出。

## 下载与运行

从 [最新 GitHub Release](https://github.com/qwerttt-1/zzz-auto-auction/releases/latest) 的 **Assets** 下载 `zzz-auto-auction-win-x64.exe`，放到可写目录后双击运行。无需另外安装 Python 或解压。自动点击模式会请求管理员权限，运行日志保存在 EXE 旁边。

适用环境：Windows 10/11 x64、简体中文游戏窗口，游戏客户区约为 2560×1440。

## 开发者：自行构建

如需自行生成便携 ZIP，在 Windows x64 上使用已安装 NumPy、SciPy 和 Pillow 的 CPython 3.13，在仓库根目录运行：

```sh
python build_portable.py
```

生成的 ZIP 位于 `dist/`。完整解压到可写目录后，双击「启动拍卖.cmd」运行。
