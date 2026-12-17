"""Universal MuMu emulator logcat + HTTP/HTTPS/WebSocket capture CLI."""
import argparse
import atexit
import collections
import ctypes
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ADDON_PATH = ROOT / "capture_addon.py"

ADB_CANDIDATES = (
    r"D:\Program Files\Netease\MuMu\nx_main\adb.exe",
    r"C:\Program Files\Netease\MuMu\nx_main\adb.exe",
    r"D:\Program Files\Netease\MuMu\nx_device\12.0\shell\adb.exe",
    r"C:\Program Files\Netease\MuMu\nx_device\12.0\shell\adb.exe",
    r"D:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
    r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
)

MANAGER_CANDIDATES = (
    r"D:\Program Files\Netease\MuMu\nx_main\MuMuManager.exe",
    r"C:\Program Files\Netease\MuMu\nx_main\MuMuManager.exe",
    r"D:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe",
    r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe",
)

FALLBACK_PORTS = (16384, 7555)


def sanitize_name(value: str, fallback: str = "app") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("._-")
    return cleaned[:64] or fallback


def find_adb() -> str:
    env_adb = os.environ.get("MUMU_ADB", "").strip()
    if env_adb and Path(env_adb).is_file():
        return env_adb
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    for candidate in ADB_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("未找到 adb.exe，请设置环境变量 MUMU_ADB 或确认 MuMu 安装目录")


def find_mumu_manager() -> str | None:
    env_mgr = os.environ.get("MUMU_MANAGER", "").strip()
    if env_mgr and Path(env_mgr).is_file():
        return env_mgr
    for candidate in MANAGER_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _run_quiet(cmd: list[str], timeout: int = 8) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _mumu_ports() -> list[int]:
    mgr = find_mumu_manager()
    if not mgr:
        return []
    try:
        res = _run_quiet([mgr, "info", "-v", "all"], timeout=8)
        if res.returncode != 0 or not res.stdout.strip():
            return []
        data = json.loads(res.stdout)
        entries = list(data.values()) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        ports = []
        for item in entries:
            if isinstance(item, dict) and item.get("is_process_started"):
                port = item.get("adb_port")
                if isinstance(port, int) and port > 0:
                    ports.append(port)
        return ports
    except Exception:
        return []


def _parse_adb_devices(output: str) -> list[str]:
    serials = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


def discover_devices(adb: str) -> list[str]:
    for port in _mumu_ports():
        try:
            _run_quiet([adb, "connect", f"127.0.0.1:{port}"], timeout=5)
        except Exception:
            pass
    serials = _parse_adb_devices(_run_quiet([adb, "devices", "-l"], timeout=5).stdout)
    if not serials:
        for port in FALLBACK_PORTS:
            try:
                _run_quiet([adb, "connect", f"127.0.0.1:{port}"], timeout=4)
            except Exception:
                pass
        serials = _parse_adb_devices(_run_quiet([adb, "devices", "-l"], timeout=5).stdout)
    return serials


def foreground_package(adb: str, serial: str) -> str:
    for subcmd in (
        ["shell", "dumpsys", "activity", "activities"],
        ["shell", "dumpsys", "window"],
    ):
        try:
            out = _run_quiet([adb, "-s", serial, *subcmd], timeout=6).stdout
            for pat in (
                r"(?:topResumedActivity|mResumedActivity|mFocusedApp|mCurrentFocus)=[^\r\n]*?\s([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/",
                r"ResumedActivity:\s*ActivityRecord\{[^\r\n]*?\s([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/",
            ):
                m = re.search(pat, out)
                if m:
                    return m.group(1)
        except Exception:
            continue
    return ""


def detect_host_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _wait_port(port: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def set_proxy(adb: str, serial: str, host_ip: str, port: int) -> None:
    res = _run_quiet([adb, "-s", serial, "shell", "settings", "put", "global", "http_proxy", f"{host_ip}:{port}"])
    if res.returncode != 0:
        raise RuntimeError(f"设置模拟器代理失败: {res.stderr.strip() or res.stdout.strip()}")


def reset_proxy(adb: str, serial: str) -> None:
    try:
        _run_quiet(
            [
                adb,
                "-s",
                serial,
                "shell",
                "settings put global http_proxy :0; "
                "settings delete global http_proxy; "
                "settings delete global global_http_proxy_host; "
                "settings delete global global_http_proxy_port; "
                "settings delete global global_http_proxy_exclusion_list",
            ],
            timeout=4,
        )
    except Exception:
        pass


def _install_win_ctrl_handler(on_close, on_interrupt):
    """Register a Windows console control handler so closing the window resets the proxy."""
    if os.name != "nt":
        return lambda: None
    try:
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)
        kernel32 = ctypes.windll.kernel32

        @handler_type
        def _handler(ctrl_type: int) -> bool:
            if ctrl_type in (0, 1):  # CTRL_C_EVENT, CTRL_BREAK_EVENT
                on_interrupt()
                return True
            if ctrl_type in (2, 5, 6):  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT
                on_close()
                return False
            return False

        if not kernel32.SetConsoleCtrlHandler(_handler, True):
            return lambda: None
    except Exception:
        return lambda: None

    def _uninstall() -> None:
        try:
            kernel32.SetConsoleCtrlHandler(_handler, False)
        except Exception:
            pass

    return _uninstall


def ensure_mitm_cert() -> Path:
    cert_dir = Path.home() / ".mitmproxy"
    pem = cert_dir / "mitmproxy-ca-cert.pem"
    cer = cert_dir / "mitmproxy-ca-cert.cer"
    if not pem.exists() or not cer.exists():
        from mitmproxy.certs import CertStore
        CertStore.from_store(cert_dir, "mitmproxy", 2048)
    return pem


def openssl_subject_hash_old(pem_bytes: bytes) -> str:
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(pem_bytes)
    der = cert.subject.public_bytes()
    digest = hashlib.md5(der).digest()[:4]
    val = struct.unpack("<I", digest)[0]
    return f"{val:08x}"


def sync_apex_cacerts(adb: str, serial: str, cert_hash: str = "") -> bool:
    """Bind-mount system cacerts onto Android 14+ APEX Conscrypt cacerts in init and zygote namespaces."""
    try:
        if not cert_hash:
            cert_hash = openssl_subject_hash_old(ensure_mitm_cert().read_bytes())
        _run_quiet([adb, "-s", serial, "root"], timeout=5)
        shell_cmd = (
            "if [ ! -d /apex/com.android.conscrypt/cacerts ]; then echo NO_APEX; exit 0; fi; "
            f"if [ -f /apex/com.android.conscrypt/cacerts/{cert_hash}.0 ]; then echo ALREADY_SYNCED; exit 0; fi; "
            f"if [ ! -f /system/etc/security/cacerts/{cert_hash}.0 ]; then echo NO_SYS_CERT; exit 0; fi; "
            "mount --bind /system/etc/security/cacerts /apex/com.android.conscrypt/cacerts; "
            "for pid in $(pidof zygote zygote64); do "
            "nsenter --mount=/proc/$pid/ns/mnt -- mount --bind /system/etc/security/cacerts /apex/com.android.conscrypt/cacerts 2>/dev/null || true; "
            "done; "
            f"[ -f /apex/com.android.conscrypt/cacerts/{cert_hash}.0 ] && echo SYNCED"
        )
        res = _run_quiet([adb, "-s", serial, "shell", shell_cmd], timeout=8)
        out = res.stdout or ""
        return "ALREADY_SYNCED" in out or "SYNCED" in out
    except Exception:
        return False


def cmd_devices(args) -> int:
    adb = find_adb()
    print(f"ADB: {adb}")
    serials = discover_devices(adb)
    if not serials:
        print("未检测到在线的 MuMu 模拟器（请先启动模拟器并开启 ADB 调试）。")
        return 1
    for serial in serials:
        pkg = foreground_package(adb, serial) or "未知"
        print(f"  设备: {serial} | 前台应用: {pkg}")
    return 0


def cmd_install_cert(args) -> int:
    adb = find_adb()
    serials = discover_devices(adb)
    serial = args.device or (serials[0] if serials else "")
    if not serial:
        print("未检测到在线的 MuMu 模拟器。")
        return 1
    pem = ensure_mitm_cert()
    cer = pem.with_suffix(".cer")
    cert_hash = openssl_subject_hash_old(pem.read_bytes())
    print(f"证书路径: {pem} (hash={cert_hash})")
    _run_quiet([adb, "-s", serial, "push", str(cer), "/sdcard/Download/mitmproxy-ca-cert.cer"], timeout=10)
    print("已推送到模拟器: /sdcard/Download/mitmproxy-ca-cert.cer")

    # Attempt Root system CA install (works when MuMu Root + writable /system is enabled).
    _run_quiet([adb, "-s", serial, "root"], timeout=6)
    _run_quiet([adb, "-s", serial, "remount"], timeout=6)
    system_target = f"/system/etc/security/cacerts/{cert_hash}.0"
    push_res = _run_quiet([adb, "-s", serial, "push", str(pem), system_target], timeout=10)
    if push_res.returncode == 0:
        _run_quiet([adb, "-s", serial, "shell", "chmod", "644", system_target], timeout=5)
        _run_quiet([adb, "-s", serial, "shell", "chcon", "u:object_r:system_security_cacerts_file:s0", system_target], timeout=5)
        print(f"已成功安装为系统级 Root 证书: {system_target}")
        if sync_apex_cacerts(adb, serial, cert_hash):
            print("已同步 Android 14+ APEX 系统证书目录（若目标 App 已在运行，请重启该 App 生效）。")
        return 0

    print("未能直接写入 /system（常见于未开启 Root 或只读系统分区），已改为推送到下载目录。")
    print("请在模拟器内操作：设置 -> 安全 -> 从存储设备安装 -> 选择 Download/mitmproxy-ca-cert.cer。")
    return 0


def cmd_reset_proxy(args) -> int:
    adb = find_adb()
    serials = discover_devices(adb)
    serial = args.device or (serials[0] if serials else "")
    if not serial:
        print("未检测到在线的 MuMu 模拟器。")
        return 1
    reset_proxy(adb, serial)
    print(f"已还原模拟器 {serial} 的全局代理设置。")
    return 0


def _count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("rb") as fh:
        return sum(1 for _ in fh)


def write_summary(session_dir: Path) -> Path:
    meta = json.loads((session_dir / "meta.json").read_text(encoding="utf-8")) if (session_dir / "meta.json").exists() else {}
    net_path = session_dir / "network.jsonl"
    ws_path = session_dir / "websocket.jsonl"
    log_path = session_dir / "logcat.log"

    endpoints = collections.Counter()
    hosts = collections.Counter()
    statuses = collections.Counter()
    net_count = 0
    if net_path.exists():
        for line in net_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            net_count += 1
            hosts[rec.get("host") or "-"] += 1
            path_only = str(rec.get("path") or "").split("?", 1)[0]
            endpoints[f"{rec.get('method', '')} {rec.get('host', '')}{path_only}"] += 1
            statuses[str(rec.get("status") or "-")] += 1

    ws_count = 0
    ws_hosts = collections.Counter()
    if ws_path.exists():
        for line in ws_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            ws_count += 1
            ws_hosts[f"{rec.get('direction', '?')} {rec.get('host', '-')}"] += 1

    log_lines = _count_lines(log_path)
    lines = [
        f"# MuMu 抓包会话汇总",
        "",
        f"- **设备**: `{meta.get('serial', '-')}`",
        f"- **目标包名**: `{meta.get('package', '-')}`",
        f"- **标签**: `{meta.get('label', '-')}`",
        f"- **开始时间**: `{meta.get('startedAt', '-')}`",
        f"- **HTTP/HTTPS 请求数**: `{net_count}`",
        f"- **WebSocket 帧数**: `{ws_count}`",
        f"- **Logcat 行数**: `{log_lines}`",
        "",
        "## 产物文件",
        f"- `network.jsonl` ({net_count} 条)",
        f"- `websocket.jsonl` ({ws_count} 条)",
        f"- `logcat.log` ({log_lines} 行)",
        "",
        "## 高频域名",
    ]
    for host, cnt in hosts.most_common(15):
        lines.append(f"- `{host}`: {cnt}")
    if not hosts:
        lines.append("- （无 HTTP/HTTPS 记录）")

    lines.extend(["", "## 高频接口 (Top 20)"])
    for ep, cnt in endpoints.most_common(20):
        lines.append(f"- `{ep}`: {cnt}")
    if not endpoints:
        lines.append("- （无接口记录）")

    if ws_hosts:
        lines.extend(["", "## WebSocket 流量"])
        for k, cnt in ws_hosts.most_common(10):
            lines.append(f"- `{k}`: {cnt}")

    summary_path = session_dir / "summary.md"
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary_path


def _pid_of(adb: str, serial: str, package: str) -> str:
    if not package:
        return ""
    try:
        res = _run_quiet([adb, "-s", serial, "shell", "pidof", package], timeout=4)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().split()[0]
    except Exception:
        pass
    return ""


def _mitmdump_path() -> str:
    venv_exe = ROOT / ".venv" / "Scripts" / "mitmdump.exe"
    if venv_exe.is_file():
        return str(venv_exe)
    on_path = shutil.which("mitmdump")
    if on_path:
        return on_path
    raise FileNotFoundError("未找到 mitmdump，请确认已创建 .venv 并安装 mitmproxy")


def cmd_capture(args) -> int:
    adb = find_adb()
    serials = discover_devices(adb)
    serial = args.device or (serials[0] if serials else "")
    if not serial:
        print("未检测到在线的 MuMu 模拟器（请先启动模拟器并开启 ADB 调试）。")
        return 1

    package = args.package or foreground_package(adb, serial) or "all"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = sanitize_name(args.label, "") if args.label else ""
    folder = f"{stamp}-{sanitize_name(package, 'app')}" + (f"-{label}" if label else "")
    out_base = Path(args.out_dir) if args.out_dir else (ROOT / "captures")
    session_dir = out_base / folder
    session_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "serial": serial,
        "package": package,
        "label": args.label or "",
        "port": args.port,
        "proxyHost": args.proxy_host or detect_host_ip(),
        "hostFilter": args.host_filter or "",
        "startedAt": datetime.now().isoformat(timespec="seconds"),
    }
    (session_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    stop_event = threading.Event()

    def _on_signal(_sig, _frame):
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM, *((signal.SIGBREAK,) if hasattr(signal, "SIGBREAK") else ())):
        signal.signal(sig, _on_signal)

    mitm_proc = None
    log_proc = None
    log_fh = None
    proxy_set = False
    current_pid = ""
    cleanup_lock = threading.Lock()
    cleaned_up = False

    def cleanup() -> None:
        nonlocal cleaned_up
        with cleanup_lock:
            if cleaned_up:
                return
            cleaned_up = True
            stop_event.set()
            try:
                print("\n正在停止录制并还原模拟器代理...")
            except Exception:
                pass
            if proxy_set:
                reset_proxy(adb, serial)
            for proc in (log_proc, mitm_proc):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            if log_fh is not None:
                try:
                    log_fh.close()
                except Exception:
                    pass
            try:
                summary = write_summary(session_dir)
                print(f"已保存汇总: {summary}")
            except Exception:
                pass

    atexit.register(cleanup)
    uninstall_ctrl = _install_win_ctrl_handler(on_close=cleanup, on_interrupt=stop_event.set)

    try:
        if not args.no_proxy:
            mitmdump = _mitmdump_path()
            env = os.environ.copy()
            env["MUMU_CAPTURE_DIR"] = str(session_dir)
            if args.host_filter:
                env["MUMU_HOST_FILTER"] = args.host_filter
            mitm_proc = subprocess.Popen(
                [mitmdump, "-q", "-p", str(args.port), "-s", str(ADDON_PATH)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if not _wait_port(args.port, timeout=12.0):
                err = mitm_proc.stderr.read().decode("utf-8", "replace") if mitm_proc.stderr else ""
                raise RuntimeError(f"mitmdump 未能在端口 {args.port} 启动: {err[:300]}")
            sync_apex_cacerts(adb, serial)
            set_proxy(adb, serial, meta["proxyHost"], args.port)
            proxy_set = True

        if not args.no_logcat:
            _run_quiet([adb, "-s", serial, "logcat", "-c"], timeout=4)
            log_fh = (session_dir / "logcat.log").open("a", encoding="utf-8", errors="replace")

        print(f"抓包目录: {session_dir}")
        print(f"目标设备: {serial} | 应用: {package} | 代理: {meta['proxyHost']}:{args.port}" if not args.no_proxy else f"目标设备: {serial} | 应用: {package} | 仅日志模式")
        print("现在请在模拟器里操作目标 App；完成后按 Ctrl+C 停止并自动还原代理。")

        started = time.monotonic()
        while not stop_event.is_set():
            if not args.no_logcat and log_fh is not None:
                want_pid = _pid_of(adb, serial, package) if package != "all" else ""
                need_start = log_proc is None or log_proc.poll() is not None or (package != "all" and want_pid and want_pid != current_pid)
                if need_start and (package == "all" or want_pid):
                    if log_proc and log_proc.poll() is None:
                        log_proc.terminate()
                        log_proc.wait(timeout=3)
                    cmd = [adb, "-s", serial, "logcat", "-v", "threadtime"]
                    if want_pid:
                        cmd.append(f"--pid={want_pid}")
                    log_proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    current_pid = want_pid

            elapsed = int(time.monotonic() - started)
            net_cnt = _count_lines(session_dir / "network.jsonl")
            ws_cnt = _count_lines(session_dir / "websocket.jsonl")
            log_cnt = _count_lines(session_dir / "logcat.log")
            sys.stdout.write(f"\r[已录制 {elapsed:03d}s] HTTP: {net_cnt} | WS: {ws_cnt} | Logcat: {log_cnt}   ")
            sys.stdout.flush()
            if not stop_event.is_set():
                time.sleep(1.5)
    finally:
        cleanup()
        atexit.unregister(cleanup)
        uninstall_ctrl()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MuMu 模拟器通用日志与网络抓包工具")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("devices", help="查看当前连接的 MuMu 模拟器及前台应用")

    p_cert = sub.add_parser("install-cert", help="生成并推送/安装 mitmproxy HTTPS 根证书")
    p_cert.add_argument("--device", help="指定 adb 设备序列号")

    p_reset = sub.add_parser("reset-proxy", help="强制清除模拟器全局 HTTP 代理")
    p_reset.add_argument("--device", help="指定 adb 设备序列号")

    p_cap = sub.add_parser("capture", help="开始录制运行日志与 HTTP/HTTPS/WebSocket 请求")
    p_cap.add_argument("--device", help="指定 adb 设备序列号")
    p_cap.add_argument("--package", help="目标应用包名（默认自动识别前台应用）")
    p_cap.add_argument("--label", help="本次录制标签（如 online_reward）")
    p_cap.add_argument("--port", type=int, default=8888, help="本地代理监听端口（默认 8888）")
    p_cap.add_argument("--proxy-host", help="模拟器访问宿主机的 IP（默认自动检测）")
    p_cap.add_argument("--host-filter", help="仅记录包含指定域名关键字的请求（逗号分隔）")
    p_cap.add_argument("--no-proxy", action="store_true", help="只抓 logcat，不设置代理")
    p_cap.add_argument("--no-logcat", action="store_true", help="只抓网络请求，不抓 logcat")
    p_cap.add_argument("--out-dir", help="自定义输出根目录")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "devices":
        return cmd_devices(args)
    if args.command == "install-cert":
        return cmd_install_cert(args)
    if args.command == "reset-proxy":
        return cmd_reset_proxy(args)
    if args.command == "capture":
        return cmd_capture(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
