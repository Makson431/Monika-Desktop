"""Inspect Windows application candidates without starting them."""
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from contextlib import contextmanager

import pythoncom
import win32api
import winreg
from win32com.shell import shell


PACKAGES = {".msi", ".msp", ".msix", ".msixbundle", ".appx", ".appxbundle", ".appinstaller"}
INSTALLER = "Установщик"
REMOVER = "Деинсталлятор"
INSTALLED = "Установленная программа"
SHORTCUT = "Ярлык программы"
UNVERIFIED = "Программа · установка не подтверждена"
UNRESOLVED = "Цель ярлыка не подтверждена"

# Recognize conventional suffixes including compact distribution names such as
# FirefoxInstaller and chromesetup without treating every "install" substring as setup.
SETUP = re.compile(r"(?:setup(?:stub|host)?|installer|bootstrapper)(?=$|[\W_\d])|(?:^|[\W_])install(?=$|[\W_\d])|\binstallation wizard\b|\bnullsoft install system\b|\bустанов(?:щик|ка)\b", re.I)
REMOVE = re.compile(r"(?:uninstall(?:er)?|unins\d+|деинсталлятор)(?=$|[\W_\d])", re.I)


def role(text):
    if REMOVE.search(text):
        return REMOVER
    if SETUP.search(text) and "inno setup compiler" not in text.casefold():
        return INSTALLER
    return None


def version_fields(path):
    try:
        langs = win32api.GetFileVersionInfo(str(path), r"\VarFileInfo\Translation")
    except (OSError, win32api.error):
        return []
    values = []
    for language, page in langs:
        for field in ("OriginalFilename", "InternalName", "FileDescription", "ProductName"):
            try:
                value = win32api.GetFileVersionInfo(str(path),
                    f"\\StringFileInfo\\{language:04x}{page:04x}\\{field}")
            except (OSError, win32api.error):
                continue
            if value:
                values.append(value)
    return values


@contextmanager
def com_apartment():
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except pythoncom.com_error as exc:
        if exc.hresult != -2147417850:  # RPC_E_CHANGED_MODE: the thread already uses MTA.
            raise
        yield
    else:
        try:
            yield
        finally:
            pythoncom.CoUninitialize()


def shortcut_target(path):
    try:
        with com_apartment():
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                              pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
            target, _ = link.GetPath(0)
            return Path(os.path.expandvars(target)) if target else None, link.GetArguments()
    except (OSError, pythoncom.com_error):
        return None, ""


def reg_string(key, name):
    try:
        value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return os.path.expandvars(value).strip(' "') if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else ""


@lru_cache(maxsize=1)
def registered_apps(period):
    folders, files = set(), set()
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for group in ("App Paths", "Uninstall"):
                access = winreg.KEY_READ | view
                try:
                    parent = winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\{group}", 0, access)
                except OSError:
                    continue
                with parent:
                    for i in range(winreg.QueryInfoKey(parent)[0]):
                        try:
                            with winreg.OpenKey(parent, winreg.EnumKey(parent, i), 0, access) as entry:
                                value = reg_string(entry, "" if group == "App Paths" else "InstallLocation")
                        except OSError:
                            continue
                        path = Path(value)
                        if path.is_absolute() and path.parent != path:
                            (files if group == "App Paths" else folders).add(path)
    return folders, files


@dataclass(frozen=True)
class Candidate:
    path: Path
    target: Path
    args: str
    kind: str


def inspect(path, registry, known=False):
    target, args = path, ""
    kind = role(path.stem)
    if path.suffix.lower() == ".lnk":
        dest, args = shortcut_target(path)
        if dest is None or not dest.is_file():
            return Candidate(path, path, args, kind or UNRESOLVED)
        target = dest
    if target.suffix.lower() in PACKAGES:
        kind = INSTALLER
    if not kind:
        kind = role(target.stem)
    if not kind and target.stem.casefold() == "msiexec":
        kind = REMOVER if re.search(r"(?:^|\s)/(?:x|uninstall)\b", args, re.I) else INSTALLER
    if not kind and args and target.stem.casefold() in {"cmd", "powershell", "pwsh", "rundll32",
                                                          "wscript", "cscript", "explorer"}:
        kind = role(args) or UNRESOLVED
    if not kind and target.suffix.lower() == ".exe":
        for field in version_fields(target):
            kind = role(field)
            if kind:
                break
    if not kind:
        folders, files = registry
        if target in files or any(p in folders for p in target.parents):
            kind = INSTALLED
        elif path.suffix.lower() == ".lnk" and target.suffix.lower() != ".exe":
            kind = UNRESOLVED
        elif known or path.suffix.lower() == ".appref-ms":
            kind = SHORTCUT
        else:
            kind = UNVERIFIED
    return Candidate(path, target, args, kind)

