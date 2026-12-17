# MuMu 模拟器通用抓包与日志工具

适用于任何在 MuMu 模拟器上运行的 App，一键同时录制：
- `logcat.log`（按目标 App PID 过滤的 Android 运行日志，App 重启自动重连）
- `network.jsonl`（HTTP / HTTPS 明文请求与响应，含请求头/响应头/Body/耗时）
- `websocket.jsonl`（WebSocket 双向帧，文本明文或 `base64:` 二进制）
- `summary.md`（自动汇总高频域名与接口，方便直接发给 AI 分析）

## 环境准备

```powershell
python -m venv .venv
.\.venv\Scripts\pip install mitmproxy
```

## 快速使用（双击即可）

1. **首次抓 HTTPS 前安装证书**：双击 [安装抓包证书.cmd](安装抓包证书.cmd)
   - 建议先在 MuMu 12 开启 Root 与可写系统盘：`设备设置 / 多开器齿轮 -> 磁盘 -> 磁盘共享 -> 可写系统盘`、`其他 -> 开启手机 Root 权限`，保存并重启模拟器；
   - 若模拟器已开启 Root 且系统分区可写，会自动装入系统证书目录；在 **Android 14 / 15** 上还会自动将 `/system/etc/security/cacerts` bind-mount 同步到 `/apex/com.android.conscrypt/cacerts`（含 `zygote` / `zygote64` 命名空间），若目标 App 已在运行请重启该 App 一次；
   - 若提示只读，会在模拟器 `/sdcard/Download/mitmproxy-ca-cert.cer` 放好证书，在模拟器「设置 -> 安全 -> 从存储设备安装」点一下即可（仅对信任用户证书的 App 有效）。
2. **开始抓包与日志**：双击 [开始抓包.cmd](开始抓包.cmd)
   - 自动识别当前 MuMu 设备与前台 App 包名（直接回车即使用前台 App）；**建议先进入目标 App 再启动，或在提示包名时手动输入包名**，否则在桌面启动会把桌面 `app.lawnchair` 记为目标包名导致 `logcat.log` 录不到游戏日志；
   - 设置代理前会自动重新同步 Android 14+ APEX 系统证书挂载（模拟器重启后无需重新安装证书）；
   - 在模拟器里操作你要抓取的功能，完成后按 `Ctrl+C` **或直接点击窗口右上角 `×` 关闭窗口**；
   - 工具会自动停止 `mitmdump` / `logcat` 监听、彻底清除模拟器代理（`http_proxy` 及 `global_http_proxy_*`）并生成 `captures/<时间>-<包名>-<标签>/summary.md`。
3. **异常断电/强杀兜底**：仅在任务管理器强杀进程、断电或模拟器卡顿导致 5 秒清理超时时，双击 [还原模拟器代理.cmd](还原模拟器代理.cmd) 即可立即恢复。

## 命令行用法

```powershell
# 查看设备与当前前台 App 包名
.\.venv\Scripts\python.exe mumu_capture.py devices

# 开始录制（自动识别前台 App）
.\.venv\Scripts\python.exe mumu_capture.py capture --label online_reward

# 指定包名与域名过滤
.\.venv\Scripts\python.exe mumu_capture.py capture --package com.example.game --host-filter api.example.com --label login
```

## 运行测试

```powershell
python -m unittest -v
```
