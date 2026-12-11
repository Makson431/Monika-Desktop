import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

if sys.platform != "win32":
    raise unittest.SkipTest("Windows shortcuts and installation registry")

from win32com.client import Dispatch
from actions import run_command
from app_search import application
from settings import Settings


class SpokenApps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.roots = self.enterContext(patch("app_search.drive_roots", return_value=[self.root]))
        names = ["Discord", "Visual Studio Code", "Google Chrome", "Roblox Player",
                 "Studio Green", "Studio Blue"]
        self.apps = {}
        for name in names:
            exe = self.root / (name + ".exe")
            exe.touch()
            path = self.root / (name + ".lnk")
            link = Dispatch("WScript.Shell").CreateShortcut(str(path))
            link.TargetPath = str(exe)
            link.Save()
            self.apps[name.casefold()] = path

    def test_alias_typo_and_phonetic_launch(self):
        with patch("app_search.shortcuts", return_value=self.apps), patch("app_search.os.startfile") as launch:
            for spoken, title in [("дискорд", "Discord"), ("дискордд", "Discord"),
                                  ("ви эс код", "Visual Studio Code"), ("роблокс", "Roblox Player")]:
                run_command("Открой " + spoken, Settings(), None)
                launch.assert_called_with(str(self.apps[title.casefold()]))

    def test_search_and_ambiguous_names_only_list_candidates(self):
        with patch("app_search.shortcuts", return_value=self.apps), patch("app_search.os.startfile") as launch:
            self.assertIn("Google Chrome", run_command("Найди приложение хром", Settings(), None).text)
            reply = run_command("Запусти studio", Settings(), None)
            self.assertIn("Studio Blue", reply.text)
            self.assertIn("Studio Green", reply.text)
            launch.assert_not_called()

    def test_portable_copies_and_absolute_launch(self):
        second = self.root / "other-volume"
        self.roots.return_value = [self.root / "first", second]
        for root in self.roots.return_value:
            folder = root / "Portable tools"
            folder.mkdir(parents=True)
            (folder / "Discord.exe").touch()
        with patch("app_search.shortcuts", return_value={}), patch("app_search.os.startfile") as launch:
            reply = application("дискорд")
            for root in self.roots.return_value:
                self.assertIn(str(root / "Portable tools" / "Discord.exe"), reply.text)
            launch.assert_not_called()
            chosen = second / "Portable tools" / "Discord.exe"
            application(f'"{chosen}"')
            launch.assert_called_once_with(str(chosen))

    def test_cancelled_scan_can_retry(self):
        (self.root / "PhotoTool.exe").touch()
        cancel = threading.Event()
        with patch("app_search.shortcuts", return_value={}):
            with self.assertRaises(InterruptedError):
                application("PhotoTool", True, cancel, lambda _: cancel.set())
            cancel.clear()
            self.assertIn("PhotoTool.exe", application("PhotoTool", True, cancel).text)

    def test_checks_every_copy_even_when_start_menu_has_exact_name(self):
        installed = self.apps["discord"].with_suffix(".exe")
        downloads = self.root / "other-volume"
        downloads.mkdir()
        disguised = downloads / "Discord.exe"
        disguised.touch()
        msi = downloads / "Discord.msi"
        msi.touch()
        with patch("app_search.shortcuts", return_value=self.apps), patch(
            "app_search.registered_apps", return_value=(set(), {installed})
        ), patch("app_identity.version_fields", side_effect=lambda p:
                 ["Acme Setup.exe"] if p == disguised else []) as fields, patch("app_search.os.startfile") as launch:
            result = application("Discord", True).text
            self.assertIn(f"Установщик — {disguised}", result)
            self.assertIn(f"Установщик — {msi}", result)
            self.assertIn("Установленная программа", result)
            launch.assert_not_called()
            fields.reset_mock()
            application("Discord")
            fields.assert_any_call(disguised)
            launch.assert_called_once_with(str(self.apps["discord"]))

    def test_installer_shortcut_and_uninstall_are_never_launched_as_apps(self):
        folder = self.root / "Installer tests"
        folder.mkdir()
        target = folder / "NoteSetup.exe"
        target.touch()
        alias = folder / "Note.lnk"
        link = Dispatch("WScript.Shell").CreateShortcut(str(alias))
        link.TargetPath = str(target)
        link.Save()
        with patch("app_search.shortcuts", return_value={"note": alias}), patch("app_search.os.startfile") as launch:
            self.assertIn("Установщик", application("Note").text)
            self.assertIn("Установщик", application(str(alias)).text)
            uninstall = folder / "unins000.exe"
            uninstall.touch()
            self.assertIn("Деинсталлятор", application(str(uninstall)).text)
            launch.assert_not_called()

    def test_open_pycharm_selects_registered_gui_launcher(self):
        current = self.root / "PyCharm 2026.3" / "bin"
        portable = self.root / "other-drive" / "PyCharm 2024.1" / "bin"
        current.mkdir(parents=True)
        portable.mkdir(parents=True)
        gui = current / "pycharm64.exe"
        for path in (gui, current / "pycharm.exe", portable / "pycharm64.exe"):
            path.touch()
        shortcut = self.root / "PyCharm 2026.3.lnk"
        link = Dispatch("WScript.Shell").CreateShortcut(str(shortcut))
        link.TargetPath = str(gui)
        link.Save()
        with patch("app_search.shortcuts", return_value={"pycharm 2026 3": shortcut}), patch(
            "app_search.registered_apps", return_value=({current.parent}, set())
        ), patch("app_search.os.startfile") as launch:
            report = run_command("Найди приложение PyCharm", Settings(), None)
            self.assertIn(str(portable), report.text)
            launch.assert_not_called()
            reply = run_command("Открой пайчарм.", Settings(), None)
            launch.assert_called_once_with(str(gui))
            self.assertEqual(reply.text, "Открыла PyCharm.")
