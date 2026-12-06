"""Installed-app tests: the Apps & Features entry, the shortcuts and ``--uninstall``.

Every registry test uses a throwaway key under HKCU and temporary folders, so it
never touches the real Auto Piano Studio entry, the user's Desktop or the Start
menu. No test sends a key or writes into the user's data folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QMessageBox

import app_install
import main as M
import shortcut
import version
from test_library import WindowCase

#: The real copy function, captured before FakeDownload replaces it.
_REAL_COPY = app_install._copy_app


def _read_target(lnk: Path) -> str:
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK)\n"
              "Write-Output $s.TargetPath\n")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=30,
                            env=dict(os.environ, LNK=str(lnk)))
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return (result.stdout or "").strip()


class FakeDownload:
    """A temporary 'downloaded .exe', program folder, shortcuts folder and entry."""

    def __init__(self, case: unittest.TestCase) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.source = self.tmp / "Downloads"
        self.source.mkdir()
        (self.source / app_install.EXE_NAME).write_bytes(b"fake exe")
        self.target = self.tmp / "Programs" / "Auto Piano Studio"
        self.start_menu = self.tmp / "Start Menu"
        self.desktop = self.tmp / "Desktop"
        self.data = self.tmp / "data"
        self.data.mkdir()
        self.key = f"AutoPianoStudioTest{os.getpid()}"
        env = mock.patch.dict(os.environ, {
            app_install.DIR_ENV: str(self.target),
            app_install.KEY_ENV: self.key,
            shortcut.START_MENU_ENV: str(self.start_menu),
            shortcut.DESKTOP_ENV: str(self.desktop),
            "AUTOPIANO_DATA_DIR": str(self.data),
        })
        env.start()
        case.addCleanup(env.stop)
        case.addCleanup(self.drop_key)
        self.patches = [
            mock.patch.object(app_install.paths, "is_frozen", return_value=True),
            mock.patch.object(app_install.paths, "portable", return_value=False),
            mock.patch.object(app_install.paths, "exe_dir", return_value=self.source),
            mock.patch.object(app_install, "_copy_app", side_effect=self.copy),
            mock.patch.object(app_install, "_another_copy_runs", return_value=False),
        ]
        for patcher in self.patches:
            patcher.start()
            case.addCleanup(patcher.stop)

    def copy(self, source: Path, target: Path) -> None:
        """Stand in for the real copy: a tiny file instead of the 60 MB .exe."""
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.source / app_install.EXE_NAME, target / app_install.EXE_NAME)

    def drop_key(self) -> None:
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER,
                             f"{app_install.UNINSTALL_ROOT}\\{self.key}")
        except OSError:
            pass


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pkg = FakeDownload(self)

    def test_install_copies_the_app_and_writes_the_apps_entry(self) -> None:
        ok, message = app_install.install()
        self.assertTrue(ok, message)
        self.assertTrue((self.pkg.target / app_install.EXE_NAME).is_file())

        info = app_install.installed()
        self.assertIsNotNone(info)
        self.assertEqual(info.location.resolve(), self.pkg.target.resolve())
        self.assertTrue(app_install.is_installed())

        values = app_install._values(info.hive, info.key, 0)
        assert values is not None
        self.assertEqual(values["DisplayName"], version.APP_NAME)
        self.assertEqual(values["InstallLocation"], str(self.pkg.target))
        self.assertIn("--uninstall", str(values["UninstallString"]))
        self.assertIn("--uninstall --quiet", str(values["QuietUninstallString"]))
        self.assertIn(app_install.EXE_NAME, str(values["DisplayIcon"]))
        self.assertEqual(values["DisplayVersion"], version.__version__)
        self.assertEqual(values["Publisher"], version.PUBLISHER)
        self.assertEqual(values["NoModify"], 1)
        self.assertGreater(int(values["EstimatedSize"]), 0)
        self.assertTrue(app_install.running_from_install() is False)

    def test_install_creates_the_start_menu_and_desktop_shortcuts(self) -> None:
        ok, message = app_install.install()
        self.assertTrue(ok, message)
        exe = self.pkg.target / app_install.EXE_NAME
        menu = self.pkg.start_menu / shortcut.SHORTCUT_NAME
        desk = self.pkg.desktop / shortcut.SHORTCUT_NAME
        self.assertTrue(menu.is_file(), message)
        self.assertTrue(desk.is_file(), message)
        self.assertEqual(Path(_read_target(menu)).resolve(), exe.resolve())
        self.assertEqual(Path(_read_target(desk)).resolve(), exe.resolve())

    def test_uninstall_removes_the_entry_and_shortcuts_but_keeps_songs(self) -> None:
        song = self.pkg.data / "My Song.txt"
        song.write_text("c d e", encoding="utf-8")
        self.assertTrue(app_install.install()[0])
        self.assertTrue(app_install.is_installed())

        ok, message = app_install.uninstall()
        self.assertTrue(ok, message)
        self.assertFalse(self.pkg.target.exists())
        self.assertIsNone(app_install.installed())
        self.assertFalse((self.pkg.start_menu / shortcut.SHORTCUT_NAME).exists())
        self.assertFalse((self.pkg.desktop / shortcut.SHORTCUT_NAME).exists())
        self.assertTrue(song.is_file(), "the uninstaller must keep the songs")

    def test_uninstall_refuses_while_another_copy_is_running(self) -> None:
        self.assertTrue(app_install.install()[0])
        with mock.patch.object(app_install, "_another_copy_runs", return_value=True):
            ok, message = app_install.uninstall()
        self.assertFalse(ok)
        self.assertIn("close", message.lower())
        # Nothing may be removed: the running copy still needs its files.
        self.assertTrue((self.pkg.target / app_install.EXE_NAME).is_file())
        self.assertTrue((self.pkg.start_menu / shortcut.SHORTCUT_NAME).is_file())
        self.assertIsNotNone(app_install.installed())

    def test_the_running_copy_may_uninstall_itself(self) -> None:
        self.assertTrue(app_install.install()[0])
        with mock.patch.object(app_install, "_another_copy_runs", return_value=True), \
                mock.patch.object(app_install.paths, "exe_dir", return_value=self.pkg.target), \
                mock.patch.object(app_install, "_schedule_delete", return_value=True) as schedule:
            ok, message = app_install.uninstall(allow_running_self=True)
        self.assertTrue(ok, message)
        schedule.assert_called_once()
        self.assertIsNone(app_install.installed())        # the entry goes at once
        self.assertFalse((self.pkg.start_menu / shortcut.SHORTCUT_NAME).exists())

    def test_it_never_deletes_a_folder_that_is_not_the_app(self) -> None:
        stray = self.pkg.tmp / "Not ours"
        (stray / "keep").mkdir(parents=True)
        (stray / "keep" / "file.txt").write_text("x", encoding="utf-8")
        self.assertFalse(app_install._remove_tree(stray))
        self.assertTrue((stray / "keep" / "file.txt").is_file())

    def test_uninstall_without_an_install_says_so(self) -> None:
        ok, message = app_install.uninstall()
        self.assertFalse(ok)
        self.assertIn("not installed", message)

    def test_copying_a_one_file_build_copies_only_the_exe(self) -> None:
        _REAL_COPY(self.pkg.source, self.pkg.target)
        copied = self.pkg.target / app_install.EXE_NAME
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_bytes(), Path(sys.executable).read_bytes())

    def test_copying_a_folder_build_leaves_portable_mode_and_songs_behind(self) -> None:
        bundle = self.pkg.tmp / "portable"
        (bundle / "_internal").mkdir(parents=True)
        (bundle / "_internal" / "Qt6Core.dll").write_bytes(b"dll")
        (bundle / app_install.EXE_NAME).write_bytes(b"exe")
        (bundle / "portable.txt").write_text("", encoding="utf-8")
        (bundle / "My Song.txt").write_text("c d e", encoding="utf-8")
        (bundle / "crash_log.txt").write_text("boom", encoding="utf-8")
        _REAL_COPY(bundle, self.pkg.target)
        self.assertTrue((self.pkg.target / app_install.EXE_NAME).is_file())
        self.assertTrue((self.pkg.target / "_internal" / "Qt6Core.dll").is_file())
        self.assertFalse((self.pkg.target / "portable.txt").exists())
        self.assertFalse((self.pkg.target / "My Song.txt").exists())
        self.assertFalse((self.pkg.target / "crash_log.txt").exists())

    def test_install_refuses_a_source_checkout(self) -> None:
        with mock.patch.object(app_install.paths, "is_frozen", return_value=False):
            ok, message = app_install.install()
        self.assertFalse(ok)
        self.assertIn("source", message)

    def test_install_refuses_portable_mode(self) -> None:
        with mock.patch.object(app_install.paths, "portable", return_value=True):
            ok, message = app_install.install()
        self.assertFalse(ok)
        self.assertIn("portable", message.lower())

    def test_uninstall_is_a_command_line_option(self) -> None:
        args = M.parse_args(["--uninstall", "--quiet"])
        self.assertTrue(args.uninstall)
        self.assertTrue(args.quiet)
        self.assertFalse(M.parse_args([]).uninstall)




@unittest.skipUnless(sys.platform == "win32", "Windows only")
class ShortcutTests(unittest.TestCase):
    def test_the_start_menu_shortcut_launches_the_given_exe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Programs"
            with mock.patch.dict(os.environ, {shortcut.START_MENU_ENV: str(folder)}):
                ok, message = shortcut.create_start_menu_shortcut(Path(sys.executable))
            self.assertTrue(ok, message)
            lnk = folder / shortcut.SHORTCUT_NAME
            self.assertTrue(lnk.is_file(), message)
            self.assertEqual(Path(_read_target(lnk)).resolve(), Path(sys.executable).resolve())

    def test_the_desktop_folder_is_known(self) -> None:
        desk = shortcut.desktop_dir()
        self.assertIsNotNone(desk)
        self.assertTrue(Path(desk).is_absolute())


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class UninstallCommandTests(unittest.TestCase):
    """Settings > Apps and ``--uninstall`` go through main.uninstall_app."""

    @staticmethod
    def _entry() -> SimpleNamespace:
        folder = Path("C:/Program Files/Auto Piano Studio")
        return SimpleNamespace(location=folder, exe=folder / app_install.EXE_NAME)

    def test_nothing_installed_is_reported_without_asking(self) -> None:
        with mock.patch.object(app_install, "installed", return_value=None), \
                mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(QMessageBox, "question") as question, \
                mock.patch.object(app_install, "uninstall") as uninstall:
            self.assertEqual(M.uninstall_app(), 1)
            self.assertEqual(M.uninstall_app(quiet=True), 1)
        question.assert_not_called()
        uninstall.assert_not_called()
        info.assert_called_once()

    def test_cancelling_removes_nothing(self) -> None:
        with mock.patch.object(app_install, "installed", return_value=self._entry()), \
                mock.patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.No), \
                mock.patch.object(app_install, "uninstall") as uninstall:
            self.assertEqual(M.uninstall_app(), 0)
        uninstall.assert_not_called()

    def test_confirming_uninstalls(self) -> None:
        with mock.patch.object(app_install, "installed", return_value=self._entry()), \
                mock.patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(QMessageBox, "information") as info, \
                mock.patch.object(app_install, "uninstall",
                                  return_value=(True, "uninstalled; songs kept")):
            self.assertEqual(M.uninstall_app(), 0)
            info.assert_called_once()


class AboutInstallTests(WindowCase):
    """The About card is where a packaged build offers (and removes) the install."""

    def test_about_page_has_install_and_uninstall(self) -> None:
        win = self.make()
        win.show_page(3)
        self.pump(3)
        self.assertEqual(win.install_btn.text(), "Install for this PC")
        self.assertEqual(win.uninstall_btn.text(), "Uninstall")
        self.assertFalse(win.install_btn.isEnabled(), "a source checkout cannot install itself")
        self.assertIn("source", win.install_state.text().lower())

    def test_offering_install_does_nothing_for_a_source_checkout(self) -> None:
        win = self.make()
        self.assertFalse(win.maybe_offer_install())
        self.assertFalse(win._prefs.flag(app_install.OFFER_KEY))

    def test_the_one_time_offer_installs_when_accepted(self) -> None:
        win = self.make()
        with mock.patch.object(app_install, "can_install", return_value=True), \
                mock.patch.object(app_install, "is_installed", return_value=False), \
                mock.patch.object(app_install, "installed", return_value=None), \
                mock.patch.object(app_install, "install",
                                  return_value=(True, "installed")) as install, \
                mock.patch.object(QMessageBox, "information",
                                  return_value=QMessageBox.StandardButton.Ok), \
                mock.patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(win.maybe_offer_install())
        install.assert_called_once()
        self.assertTrue(win._prefs.flag(app_install.OFFER_KEY))

    def test_the_one_time_offer_is_not_repeated_after_not_now(self) -> None:
        win = self.make()
        with mock.patch.object(app_install, "can_install", return_value=True), \
                mock.patch.object(app_install, "is_installed", return_value=False), \
                mock.patch.object(app_install, "install") as install, \
                mock.patch.object(QMessageBox, "question",
                                  return_value=QMessageBox.StandardButton.No):
            self.assertFalse(win.maybe_offer_install())
            self.assertFalse(win.maybe_offer_install())
            install.assert_not_called()
        self.assertTrue(win._prefs.flag(app_install.OFFER_KEY))
