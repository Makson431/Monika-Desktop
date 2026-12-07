import plistlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from unix_apps import application, descriptor


class DesktopCommands(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_mac_bundle_and_installer(self):
        bundle = self.root / "Example.app"
        launcher = bundle / "Contents/MacOS/Example"
        launcher.parent.mkdir(parents=True)
        launcher.touch()
        (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Example"}))
        installer = self.root / "Example.pkg"
        installer.touch()
        with patch("unix_apps.launch") as launch:
            application(str(bundle))
            launch.assert_called_once_with(bundle, "bundle")
            self.assertIn("Установщик", application(str(installer)).text)
            self.assertEqual(launch.call_count, 1)

    def test_desktop_entry_and_ambiguous_copies(self):
        path = self.root / "Discord.desktop"
        path.write_text("[Desktop Entry]\nType=Application\nName=Discord\nExec=discord\n", encoding="utf-8")
        item = descriptor(path, desktop=True)
        self.assertEqual(item, ("Discord", "Приложение", "desktop"))
        other = self.root / "Discord.AppImage"
        entries = {path: item, other: ("Discord", "AppImage", "binary")}
        with patch("unix_apps.catalog", return_value=entries), patch("unix_apps.launch") as launch:
            self.assertIn(str(other), application("дискорд").text)
            launch.assert_not_called()
            del entries[other]
            application("дискорд")
            launch.assert_called_once_with(path, "desktop")
        self.assertIsNone(descriptor(path))

    def test_cancel_before_launch(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(InterruptedError):
            application("пайчарм", cancel=event)
