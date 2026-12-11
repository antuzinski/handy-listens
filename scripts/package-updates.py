"""Prepare the complete set of signed assets for a stable GitHub release."""
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

root = Path("package")
out = Path("dist-update")
out.mkdir()
version = json.loads(Path("src-tauri/tauri.conf.json").read_text())["version"]
base = f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/releases/download/v{version}/"
signer = Path(os.environ["RUNNER_TEMP"]) / "signer/node_modules/.bin/tauri"
platforms = {}


def asset(target, pattern, suffix, keys=()):
    [source] = (root / f"upgrade-{target}").glob(pattern)
    dest = out / f"Handy.Listens.{version}.{target}.{suffix}"
    shutil.copyfile(source, dest)
    if keys:
        subprocess.run([signer, "signer", "sign", dest], check=True, stdout=subprocess.DEVNULL)
        signature = Path(str(dest) + ".sig").read_text().strip()
        assert signature
        for key in keys:
            platforms[key] = {"url": base + dest.name, "signature": signature}


win = "x86_64-pc-windows-msvc"
asset(win, "nsis/*.exe", "setup.exe", ["windows-x86_64", "windows-x86_64-nsis"])
asset(win, "msi/*.msi", "msi", ["windows-x86_64-msi"])
for arch in ("aarch64", "x86_64"):
    target = arch + "-apple-darwin"
    asset(target, "dmg/*.dmg", "dmg")
    asset(target, "macos/*.app.tar.gz", "app.tar.gz", ["darwin-" + arch])

(out / "latest.json").write_text(json.dumps(dict(version=version, platforms=platforms,
    notes="Handy Listens desktop update", pub_date=datetime.now(timezone.utc).isoformat()), indent=2))
with (out / "SHA256SUMS.txt").open("w") as sums:
    for file in sorted(out.iterdir()):
        if file.name != "SHA256SUMS.txt":
            with file.open("rb") as stream:
                sums.write(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {file.name}\n")
