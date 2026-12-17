"""Offline unit tests for mumu_capture and capture_addon."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import capture_addon
import mumu_capture


class FakeHeaders(dict):
    pass


class CaptureTests(unittest.TestCase):
    def test_sanitize_name(self):
        self.assertEqual(mumu_capture.sanitize_name("com.demo/app?1"), "com.demo_app_1")
        self.assertEqual(mumu_capture.sanitize_name("   ", "fallback"), "fallback")

    def test_find_adb_prefers_env(self):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "adb.exe"
            fake.write_text("x", encoding="utf-8")
            with patch.dict(os.environ, {"MUMU_ADB": str(fake)}):
                self.assertEqual(mumu_capture.find_adb(), str(fake))

    def test_addon_writes_http_and_websocket_with_filter(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"MUMU_CAPTURE_DIR": td, "MUMU_HOST_FILTER": "api.example.com"}):
                addon = capture_addon.MuMuCaptureAddon()
                flow_skip = SimpleNamespace(
                    request=SimpleNamespace(pretty_host="other.com", host="other.com"),
                    response=SimpleNamespace(status_code=200, headers=FakeHeaders(), raw_content=b"no"),
                )
                addon.response(flow_skip)
                self.assertFalse((Path(td) / "network.jsonl").exists())

                flow_ok = SimpleNamespace(
                    request=SimpleNamespace(
                        pretty_host="api.example.com",
                        host="api.example.com",
                        method="POST",
                        pretty_url="https://api.example.com/v1/reward",
                        path="/v1/reward",
                        headers=FakeHeaders({"content-type": "application/json"}),
                        raw_content=b'{"id":1}',
                        timestamp_start=10.0,
                    ),
                    response=SimpleNamespace(
                        status_code=200,
                        headers=FakeHeaders({"content-type": "application/json"}),
                        raw_content=b'{"ok":true}',
                        timestamp_end=10.05,
                    ),
                )
                addon.response(flow_ok)
                net = [json.loads(line) for line in (Path(td) / "network.jsonl").read_text(encoding="utf-8").splitlines()]
                self.assertEqual(len(net), 1)
                self.assertEqual(net[0]["status"], 200)
                self.assertEqual(net[0]["reqBody"], '{"id":1}')

                ws_flow = SimpleNamespace(
                    request=SimpleNamespace(pretty_host="api.example.com", host="api.example.com", pretty_url="wss://api.example.com/ws"),
                    websocket=SimpleNamespace(messages=[SimpleNamespace(from_client=True, is_text=False, content=b"\x01\x02\x03")]),
                )
                addon.websocket_message(ws_flow)
                ws = [json.loads(line) for line in (Path(td) / "websocket.jsonl").read_text(encoding="utf-8").splitlines()]
                self.assertEqual(len(ws), 1)
                self.assertEqual(ws[0]["direction"], "C->S")
                self.assertTrue(ws[0]["payload"].startswith("base64:"))

                summary = mumu_capture.write_summary(Path(td))
                text = summary.read_text(encoding="utf-8")
                self.assertIn("POST api.example.com/v1/reward", text)
                self.assertIn("C->S api.example.com", text)

    def test_capture_always_resets_proxy_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            args = mumu_capture.build_parser().parse_args(
                ["capture", "--package", "com.demo.app", "--out-dir", td, "--no-logcat", "--proxy-host", "192.168.1.10"]
            )
            fake_proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda timeout=None: 0, stderr=None)
            with (
                patch.object(mumu_capture, "find_adb", return_value="adb.exe"),
                patch.object(mumu_capture, "discover_devices", return_value=["127.0.0.1:16384"]),
                patch.object(mumu_capture, "_mitmdump_path", return_value="mitmdump.exe"),
                patch.object(mumu_capture.subprocess, "Popen", return_value=fake_proc),
                patch.object(mumu_capture, "_wait_port", return_value=True),
                patch.object(mumu_capture, "set_proxy"),
                patch.object(mumu_capture, "reset_proxy") as reset_mock,
                patch.object(mumu_capture.time, "sleep", side_effect=RuntimeError("boom")),
            ):
                with self.assertRaises(RuntimeError):
                    mumu_capture.cmd_capture(args)
                reset_mock.assert_called_once_with("adb.exe", "127.0.0.1:16384")

    def test_reset_proxy_clears_all_proxy_keys_in_single_shell_call(self):
        with patch.object(mumu_capture, "_run_quiet") as run_mock:
            mumu_capture.reset_proxy("adb.exe", "127.0.0.1:16416")
            run_mock.assert_called_once()
            cmd = run_mock.call_args.args[0]
            self.assertEqual(cmd[:4], ["adb.exe", "-s", "127.0.0.1:16416", "shell"])
            shell_arg = cmd[4]
            for expected in (
                "http_proxy :0",
                "delete global http_proxy",
                "global_http_proxy_host",
                "global_http_proxy_port",
                "global_http_proxy_exclusion_list",
            ):
                self.assertIn(expected, shell_arg)

    def test_capture_resets_proxy_once_on_win_close_event(self):
        with tempfile.TemporaryDirectory() as td:
            args = mumu_capture.build_parser().parse_args(
                ["capture", "--package", "com.demo.app", "--out-dir", td, "--no-logcat", "--proxy-host", "192.168.1.10"]
            )
            fake_proc = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda timeout=None: 0, stderr=None)
            captured_callbacks = {}
            uninstall_calls = []

            def fake_install_handler(on_close, on_interrupt):
                captured_callbacks["on_close"] = on_close
                captured_callbacks["on_interrupt"] = on_interrupt
                return lambda: uninstall_calls.append(True)

            with (
                patch.object(mumu_capture, "find_adb", return_value="adb.exe"),
                patch.object(mumu_capture, "discover_devices", return_value=["127.0.0.1:16384"]),
                patch.object(mumu_capture, "_mitmdump_path", return_value="mitmdump.exe"),
                patch.object(mumu_capture.subprocess, "Popen", return_value=fake_proc),
                patch.object(mumu_capture, "_wait_port", return_value=True),
                patch.object(mumu_capture, "set_proxy"),
                patch.object(mumu_capture, "reset_proxy") as reset_mock,
                patch.object(mumu_capture, "_install_win_ctrl_handler", side_effect=fake_install_handler),
                patch.object(mumu_capture.time, "sleep", side_effect=lambda _s: captured_callbacks["on_close"]()),
            ):
                rc = mumu_capture.cmd_capture(args)
                self.assertEqual(rc, 0)
                reset_mock.assert_called_once_with("adb.exe", "127.0.0.1:16384")
                self.assertEqual(len(uninstall_calls), 1)

    def test_sync_apex_cacerts_bind_mounts_for_android14_plus(self):
        with patch.object(
            mumu_capture,
            "_run_quiet",
            return_value=SimpleNamespace(returncode=0, stdout="SYNCED\n", stderr=""),
        ) as run_mock:
            ok = mumu_capture.sync_apex_cacerts("adb.exe", "127.0.0.1:16416", "c8750f0d")
            self.assertTrue(ok)
            shell_call = run_mock.call_args_list[-1].args[0]
            self.assertEqual(shell_call[:4], ["adb.exe", "-s", "127.0.0.1:16416", "shell"])
            script = shell_call[4]
            self.assertIn("/apex/com.android.conscrypt/cacerts", script)
            self.assertIn("mount --bind", script)
            self.assertIn("nsenter --mount=/proc/$pid/ns/mnt", script)


if __name__ == "__main__":
    unittest.main()
