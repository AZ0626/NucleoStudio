import io
import json
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from core.config import AppConfig, RNAstructureStatus
from core.structure.models import CalculationCancelledError
from core.structure.rnastructure_engine import RNAstructureEngine
from core.updater import (
    check_for_updates,
    download_installer,
    is_newer_version,
    parse_version,
    select_installer_asset,
)
from webui.api import NucleoStudioApi


class _FakeHttpResp:
    def __init__(self, body: bytes, headers=None):
        self._buf = io.BytesIO(body)
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self):
        self.assertTrue(is_newer_version("1.0.2", "1.0.2-beta"))
        self.assertTrue(is_newer_version("v1.0.3-alpha", "1.0.2"))
        self.assertTrue(is_newer_version("1.0.2-beta.2", "1.0.2-beta"))
        self.assertTrue(is_newer_version("1.0.2-rc1", "1.0.2-beta.9"))
        self.assertFalse(is_newer_version("1.0.2-beta", "1.0.2-beta"))
        self.assertFalse(is_newer_version("1.0.2-beta", "1.0.2"))
        self.assertEqual(parse_version("v2.1.0"), (2, 1, 0, 1, 99, 0))

    def test_select_installer_asset_prefers_setup_exe(self):
        assets = [
            {"name": "NucleoStudio-Portable-win64.zip", "browser_download_url": "https://example.com/a.zip", "size": 100},
            {"name": "OtherTool.exe", "browser_download_url": "https://example.com/other.exe", "size": 200},
            {"name": "NucleoStudio-Setup-1.0.3.exe", "browser_download_url": "https://example.com/setup.exe", "size": 300},
        ]
        name, url, size = select_installer_asset(assets)
        self.assertEqual(name, "NucleoStudio-Setup-1.0.3.exe")
        self.assertEqual(url, "https://example.com/setup.exe")
        self.assertEqual(size, 300)

    def test_check_for_updates_mock_newer_and_404(self):
        payload = {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/az0626/NucleoStudio/releases/tag/v9.9.9",
            "body": "新機能を追加しました",
            "published_at": "2026-12-07T00:00:00Z",
            "assets": [
                {
                    "name": "NucleoStudio-Setup-9.9.9.exe",
                    "browser_download_url": "https://github.com/az0626/NucleoStudio/releases/download/v9.9.9/NucleoStudio-Setup-9.9.9.exe",
                    "size": 5242880,
                }
            ],
        }
        with patch(
            "core.updater.urllib.request.urlopen",
            return_value=_FakeHttpResp(json.dumps(payload).encode("utf-8")),
        ):
            info = check_for_updates("1.0.2-beta")
        self.assertTrue(info.update_available)
        self.assertEqual(info.latest_version, "9.9.9")
        self.assertEqual(info.installer_name, "NucleoStudio-Setup-9.9.9.exe")

        err_404 = urllib.error.HTTPError("https://api.github.com/...", 404, "Not Found", {}, None)
        with patch("core.updater.urllib.request.urlopen", side_effect=err_404):
            info_404 = check_for_updates("1.0.2-beta")
        self.assertFalse(info_404.update_available)
        self.assertEqual(info_404.latest_version, "1.0.2-beta")

    def test_download_installer_progress_cancel_and_scheme_check(self):
        with self.assertRaises(ValueError):
            download_installer("http://insecure.example.com/setup.exe", "setup.exe")

        with tempfile.TemporaryDirectory() as td:
            with patch("core.updater.tempfile.gettempdir", return_value=td):
                content = b"MZ" + b"0" * 1024
                progress_calls = []
                with patch("core.updater.urllib.request.urlopen", return_value=_FakeHttpResp(content)):
                    out = download_installer(
                        "https://github.com/az0626/NucleoStudio/releases/download/v1.0.3/Setup.exe",
                        "NucleoStudio-Setup-1.0.3.exe",
                        on_progress=lambda dl, tot: progress_calls.append((dl, tot)),
                    )
                self.assertTrue(out.is_file())
                self.assertEqual(out.read_bytes(), content)
                self.assertGreaterEqual(len(progress_calls), 1)
                self.assertEqual(progress_calls[-1], (len(content), len(content)))

                # キャンセル時は .part ファイルを残さず CalculationCancelledError
                cancel_ev = threading.Event()
                cancel_ev.set()
                with patch("core.updater.urllib.request.urlopen", return_value=_FakeHttpResp(content)):
                    with self.assertRaises(CalculationCancelledError):
                        download_installer(
                            "https://github.com/az0626/NucleoStudio/releases/download/v1.0.3/Setup.exe",
                            "CancelTest.exe",
                            cancel_event=cancel_ev,
                        )
                part_file = Path(td) / "NucleoStudio_Updates" / "CancelTest.exe.part"
                self.assertFalse(part_file.exists())

    def test_webui_api_update_and_open_url(self):
        api = NucleoStudioApi(
            config=AppConfig(),
            rnastructure_engine=RNAstructureEngine(status=RNAstructureStatus(available=False, message="mock")),
        )
        bad_url = api.open_external_url("file:///C:/Windows/win.ini")
        self.assertFalse(bad_url["ok"])

        with patch("core.updater.urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            res = api.check_for_updates()
        self.assertFalse(res["ok"])
        self.assertIn("release_url", res)


if __name__ == "__main__":
    unittest.main()
