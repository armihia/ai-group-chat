"""安装 AI群桌面和开始菜单入口。只更新确实属于本应用的旧入口。"""

from pathlib import Path
import os

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell, shellcon

APP_ID = "Heyi.Local.Discussion"
EXE = Path(__file__).resolve().parent.parent / "桌面版" / "AI群.exe"
OLD_EXE = EXE.with_name("合议.exe")
LEGACY = ("合议.lnk", "合议讨论室.lnk")


def shell_link():
    return pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )


def belongs(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    link = shell_link()
    try:
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
        return Path(link.GetPath(shell.SLGP_RAWPATH)[0]) in (EXE, OLD_EXE) and not link.GetArguments()
    except pythoncom.com_error:
        return False


def write_link(path: Path) -> Path:
    if not EXE.is_file():
        raise FileNotFoundError(EXE)
    if path.exists() and not belongs(path):
        raise RuntimeError("该快捷方式不属于本应用")
    link = shell_link()
    if path.exists():
        link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path), 2)
    link.SetPath(str(EXE))
    link.SetWorkingDirectory(str(EXE.parent))
    icon = EXE.with_suffix(".ico")
    if not icon.is_file():
        icon = EXE
    link.SetIconLocation(str(icon), 0)
    link.SetDescription("AI群")
    props = link.QueryInterface(propsys.IID_IPropertyStore)
    for key, value in ((pscon.PKEY_AppUserModel_ID, APP_ID), (pscon.PKEY_Title, "AI群")):
        props.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
    props.Commit()
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
    check = shell_link()
    check.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
    app = check.QueryInterface(propsys.IID_IPropertyStore).GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
    if (
        Path(check.GetPath(shell.SLGP_RAWPATH)[0]) != EXE
        or Path(check.GetIconLocation()[0]) != icon
        or app != APP_ID
    ):
        raise RuntimeError("快捷方式核验失败")
    shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW, str(path), None)
    return path


def install(folder: Path) -> Path:
    for filename in ("AI群.lnk", "AI群讨论室.lnk"):
        path = folder / filename
        if path.exists() and not belongs(path):
            continue
        old = next((folder / name for name in LEGACY if belongs(folder / name)), None)
        if old and not path.exists():
            write_link(old)
            old.rename(path)
            return path
        return write_link(path)
    raise RuntimeError("快捷方式已被其他程序占用")


def update_pinned(folder: Path) -> list[Path]:
    # 任务栏保存了快捷方式的位置。只原位更新目标、图标和标题，保留用户的固定状态。
    return [
        write_link(folder / name)
        for name in (*LEGACY, "AI群.lnk", "AI群讨论室.lnk")
        if belongs(folder / name)
    ]


if __name__ == "__main__":
    for key in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_PROGRAMS):
        print(install(Path(shell.SHGetFolderPath(0, key, None, 0))))
    pinned = Path(os.environ["APPDATA"]) / "Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"
    for shortcut in update_pinned(pinned):
        print("已更新任务栏入口", shortcut.name)
