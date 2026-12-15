"""Build Desk Companion.exe and install it for this Windows user.

  python install.py

- builds with PyInstaller (pip install pyinstaller) into agent/build/
- installs to %LOCALAPPDATA%\\Programs\\Desk Companion (closes a running copy first)
- adds Desktop and Start-menu shortcuts
- settings and art live in %APPDATA%\\DeskCompanion (kept across reinstalls)
Run it again after changing the code to update the installed app.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
NAME = "Desk Companion"
DEST = os.path.join(os.environ["LOCALAPPDATA"], "Programs", NAME)
DATA = os.path.join(os.environ["APPDATA"], "DeskCompanion")
STARTUP_LNK = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup", NAME + ".lnk")


def shortcut(lnk, target, args=""):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);$s.TargetPath=$env:TARGET;"
          "$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:DIR;$s.IconLocation=$env:TARGET;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   env={**os.environ, "LNK": lnk, "TARGET": target, "ARGS": args, "DIR": os.path.dirname(target)})


def folder(name):
    out = subprocess.run(["powershell", "-NoProfile", "-Command", f"[Environment]::GetFolderPath('{name}')"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return out


def main():
    sys.path.insert(0, HERE)
    from app import icon_image
    os.makedirs(BUILD, exist_ok=True)
    ico = os.path.join(BUILD, "icon.ico")
    icon_image(256).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    import comtypes.client                            # Live Captions reader: generate its COM wrapper now,
    comtypes.client.GetModule("UIAutomationCore.dll")  # the installed app can't write it later
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--name", NAME,
                    "--icon", ico, "--add-data", f"{os.path.join(HERE, 'art')};art",
                    "--collect-all", "winrt", "--collect-all", "comtypes", "--hidden-import", "pystray._win32",
                    "--distpath", os.path.join(BUILD, "dist"), "--workpath", os.path.join(BUILD, "work"),
                    "--specpath", BUILD, os.path.join(HERE, "app.py")], check=True)

    subprocess.run(["taskkill", "/im", NAME + ".exe", "/f"], capture_output=True)   # update a running copy
    if os.path.exists(DEST):
        shutil.rmtree(DEST)
    shutil.copytree(os.path.join(BUILD, "dist", NAME), DEST)
    exe = os.path.join(DEST, NAME + ".exe")

    # carry over settings and your own art from running it from source
    os.makedirs(DATA, exist_ok=True)
    if os.path.exists(os.path.join(HERE, "config.json")) and not os.path.exists(os.path.join(DATA, "config.json")):
        shutil.copy2(os.path.join(HERE, "config.json"), DATA)
    shutil.copytree(os.path.join(HERE, "art"), os.path.join(DATA, "art"), dirs_exist_ok=True)

    shortcut(os.path.join(folder("Desktop"), NAME + ".lnk"), exe)
    shortcut(os.path.join(folder("Programs"), NAME + ".lnk"), exe)
    if os.path.exists(STARTUP_LNK):                   # "Start with Windows" was on: point it at the exe
        shortcut(STARTUP_LNK, exe, "--hidden")
    print(f"\nInstalled: {exe}\nShortcuts: Desktop and Start menu. Settings: {DATA}")


if __name__ == "__main__":
    main()
