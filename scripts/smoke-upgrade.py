import json
import os
import platform
import shutil
import subprocess as sp
import time
import urllib.request
from pathlib import Path

win = os.name == "nt"
root = Path("src-tauri/target")
home = Path.home()
data = (Path(os.environ["APPDATA"]) if win else home / "Library/Application Support") / "com.pais.handy"
assert not (data / "settings_store.json").exists(), "expected uncontaminated runner"
for _ in range(90):
    try:
        feed = json.load(urllib.request.urlopen("https://github.com/antuzinski/handy-listens/releases/latest/download/latest.json", timeout=15))
        if feed["version"] == "0.10.3":
            break
    except OSError:
        pass
    time.sleep(20)
else:
    raise RuntimeError("published feed unavailable")
if win:
    if os.environ.get("SMOKE_INSTALLER") == "msi":
        setup, = root.glob("release/bundle/msi/*.msi")
        sp.run(["msiexec", "/i", str(setup.resolve()), "/qn", "/norestart"], check=True, timeout=180)
    else:
        setup, = root.glob("release/bundle/nsis/*.exe")
        sp.run([str(setup.resolve()), "/S"], check=True, timeout=180)
    exe, = [exe for key in ("LOCALAPPDATA","ProgramFiles","ProgramFiles(x86)")
            for folder in ("Handy Listens","Handy")
            if (exe := Path(os.environ[key]) / folder / "handy.exe").is_file()]
    def version():
        return sp.check_output(["powershell", "-NoProfile", "-Command", f"(Get-Item -LiteralPath '{exe}').VersionInfo.ProductVersion"],text=True).strip()
else:
    import plistlib
    app, = root.glob("*/release/bundle/macos/*.app")
    dest = home / "Applications" / app.name
    dest.parent.mkdir(exist_ok=True)
    sp.run(["ditto", app, dest], check=True)
    exe = dest / "Contents/MacOS/handy"
    def version():
        return plistlib.loads((dest / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]
assert version().startswith("0.10.2"), version()
sp.Popen([exe],env={**os.environ,"HANDY_CI_UPDATE_TEST":"1"})
for _ in range(180):
    if (data/"test-error.txt").exists():
        raise RuntimeError((data/"test-error.txt").read_text(encoding="utf-8"))
    try:
        if version().startswith("0.10.3"):
            break
    except (OSError,sp.SubprocessError):
        pass
    time.sleep(3)
else:
    raise RuntimeError("installed version did not change")
time.sleep(10)
prefs=json.loads((data / "settings_store.json").read_text(encoding="utf-8"))["settings"]
assert prefs["selected_language"] == prefs["app_language"] == "ru"
assert (data / "dictionary.txt").read_bytes() == b"HandySmokeTerm\n"
print("PASS: signed update 0.10.2 -> 0.10.3, both language preferences and dictionary preserved", flush=True)
