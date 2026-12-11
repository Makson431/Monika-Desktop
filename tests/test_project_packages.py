import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ide import open_pycharm
from project_packages import (
    MANAGED_REQUIREMENTS, PackageSetupError, _run, find_uv, infer_packages,
    normalize_packages, prepare_project, project_root,
)


class ProjectPackages(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "Проект с пробелами"
        self.project.mkdir()
        self.script = self.project / "game.py"
        self.script.write_text("import pygame\n", encoding="utf-8")
        self.cancel = threading.Event()
        self.python = self.project / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.calls = []
        data = patch("project_packages.DATA", self.root / "app-data")
        data.start()
        self.addCleanup(data.stop)

    def runner(self, arguments, root, cancel, log):
        self.assertEqual(root, self.project)
        self.assertIs(cancel, self.cancel)
        self.calls.append([str(arg) for arg in arguments])
        log.write_text("Installed successfully\n", encoding="utf-8")
        if arguments[1] == "venv":
            self.python.parent.mkdir(parents=True)
            self.python.touch()

    def test_generated_imports_install_into_project_environment(self):
        with patch("project_packages.find_uv", return_value="uv-tool"), patch("project_packages._run", side_effect=self.runner):
            result = prepare_project(self.script, self.cancel)
        self.assertEqual(result.python, self.python)
        self.assertEqual(result.packages, ("pygame",))
        self.assertEqual(self.calls[0][:3], ["uv-tool", "venv", str(self.project / ".venv")])
        self.assertEqual(self.calls[1][:5], ["uv-tool", "pip", "install", "--python", str(self.python)])
        self.assertEqual((self.project / MANAGED_REQUIREMENTS).read_text("utf-8"), "pygame\n")
        self.assertNotEqual(self.python, Path(sys.executable))

    def test_import_detection_excludes_stdlib_and_local_modules_and_maps_pypi_names(self):
        self.script.write_text(
            "import os, tkinter, json\nimport helpers\nfrom PIL import Image\nimport cv2\nfrom google import genai\nfrom . import local\n",
            encoding="utf-8",
        )
        (self.project / "helpers.py").touch()
        self.assertEqual(infer_packages(self.script, self.project, self.cancel), ("google-genai", "opencv-python", "pillow"))

    def test_project_scan_skips_virtual_environment(self):
        environment = self.project / ".venv" / "Lib"
        environment.mkdir(parents=True)
        (environment / "not_project.py").write_text("import unwanted_package\n", encoding="utf-8")
        self.assertEqual(infer_packages(self.project, self.project, self.cancel), ("pygame",))

    def test_existing_environment_and_pinned_requirements_are_preserved(self):
        self.python.parent.mkdir(parents=True)
        self.python.write_bytes(b"existing interpreter")
        manifest = self.project / "requirements.txt"
        manifest.write_text("pygame==2.6.1\n", encoding="utf-8")
        with patch("project_packages.find_uv", return_value="uv-tool"), patch("project_packages._run", side_effect=self.runner):
            prepare_project(self.project, self.cancel)
            prepare_project(self.project, self.cancel)
        self.assertTrue(all(call[1:3] == ["pip", "install"] for call in self.calls))
        self.assertEqual(manifest.read_text("utf-8"), "pygame==2.6.1\n")
        self.assertEqual(self.python.read_bytes(), b"existing interpreter")
        self.assertEqual((self.project / MANAGED_REQUIREMENTS).read_text("utf-8"), "pygame\n")
        self.assertIn(str(manifest), self.calls[0])

    def test_pyproject_dependencies_are_used_for_existing_projects(self):
        manifest = self.project / "pyproject.toml"
        manifest.write_text('[project]\nname="example"\nversion="1"\ndependencies=["requests>=2"]\n', encoding="utf-8")
        with patch("project_packages.find_uv", return_value="uv-tool"), patch("project_packages._run", side_effect=self.runner):
            prepare_project(self.project, self.cancel)
        self.assertIn(str(manifest), self.calls[-1])

    def test_nested_file_uses_environment_at_project_root(self):
        (self.project / "pyproject.toml").write_text('[project]\nname="example"\nversion="1"\n', encoding="utf-8")
        nested = self.project / "src" / "main.py"
        nested.parent.mkdir()
        nested.touch()
        self.assertEqual(project_root(nested), self.project)

    def test_stdlib_only_file_does_not_download_packages_when_editing(self):
        self.script.write_text("import os, tkinter\n", encoding="utf-8")
        with patch("project_packages.find_uv") as installer:
            result = prepare_project(self.script, self.cancel, always=False)
        installer.assert_not_called()
        self.assertIsNone(result.python)
        self.assertFalse((self.project / ".venv").exists())

    def test_package_names_cannot_inject_installer_options_or_commands(self):
        for name in ("--upgrade", "pygame; calc.exe", "https://example.com/file.whl", "name\nother"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                normalize_packages([name])
        self.assertEqual(normalize_packages(["PIL", "pillow", "tkinter"]), ("pillow",))

    def test_cancelled_setup_does_not_create_environment_or_start_installer(self):
        self.cancel.set()
        with patch("project_packages._run") as run:
            with self.assertRaises(InterruptedError):
                prepare_project(self.script, self.cancel)
        run.assert_not_called()
        self.assertFalse((self.project / ".venv").exists())

    def test_installer_failure_is_reported_and_source_file_remains(self):
        with patch("project_packages.find_uv", return_value="uv-tool"), patch(
            "project_packages._run", side_effect=PackageSetupError("Package not found")
        ):
            with self.assertRaisesRegex(PackageSetupError, "Package not found"):
                prepare_project(self.script, self.cancel)
        self.assertEqual(self.script.read_text("utf-8"), "import pygame\n")

    def test_packaged_uv_is_used_without_an_external_python(self):
        binary = self.root / "tools" / ("uv.exe" if os.name == "nt" else "uv")
        binary.parent.mkdir()
        binary.touch()
        with patch("project_packages.ROOT", self.root), patch("project_packages.shutil.which", return_value=None):
            self.assertEqual(find_uv(), str(binary))

    def test_pycharm_opens_project_folder_with_environment_and_selected_file(self):
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        with patch("ide.find_pycharm", return_value=Path("pycharm64.exe")), patch("ide.subprocess.Popen") as process:
            open_pycharm(self.script)
        process.assert_called_once_with(["pycharm64.exe", str(self.project), str(self.script)], shell=False)

    def test_failed_installer_process_includes_its_log(self):
        log = self.root / "failed-install.log"
        with self.assertRaises(PackageSetupError) as failure:
            _run([sys.executable, "-c", "print('DEPENDENCY_TEST_FAILURE'); raise SystemExit(3)"],
                 self.project, self.cancel, log)
        self.assertIn("DEPENDENCY_TEST_FAILURE", str(failure.exception))
        self.assertIn(str(log), str(failure.exception))

    def test_cancel_stops_a_running_installer_process(self):
        from project_packages import _start_process

        processes = []

        def start(*args):
            process = _start_process(*args)
            processes.append(process)
            return process

        timer = threading.Timer(0.3, self.cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with patch("project_packages._start_process", side_effect=start):
            with self.assertRaises(InterruptedError):
                _run([sys.executable, "-c", "import time; time.sleep(30)"], self.project, self.cancel,
                     self.root / "cancelled-install.log")
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())

    def test_application_shutdown_stops_registered_installers(self):
        from project_packages import _ACTIVE_PROCESSES, stop_installers

        def shutdown():
            self.cancel.set()
            stop_installers()

        timer = threading.Timer(0.3, shutdown)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(InterruptedError):
            _run([sys.executable, "-c", "import time; time.sleep(30)"], self.project, self.cancel,
                 self.root / "shutdown-install.log")
        timer.join(3)
        self.assertFalse(timer.is_alive())
        self.assertFalse(_ACTIVE_PROCESSES)
