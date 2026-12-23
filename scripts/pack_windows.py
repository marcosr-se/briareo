"""Put the Windows app in a zip, and check that nothing is missing in it.

uv run python scripts/pack_windows.py dist/Briareo Briareo.zip
"""

import sys
import zipfile
from pathlib import Path

app, target = Path(sys.argv[1]), Path(sys.argv[2])
files = sorted(file for file in app.rglob("*") if file.is_file())
names = {file.relative_to(app).as_posix() for file in files}
needed = {"Briareo.exe", "briareo-hook.exe", "Briareo.exe.config", "_internal/briareo/web/index.html", "_internal/briareo/opencode/index.js",
          *(f"_internal/licenses/{name}.txt" for name in ("Briareo", "Python", "python-openssl-3", "pywebview", "pythonnet", "webview2"))}
if missing := needed - names:
    raise SystemExit(f"Missing: {', '.join(sorted(missing))}")

with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
    for file in files:
        out.write(file, Path("Briareo", file.relative_to(app)))
with zipfile.ZipFile(target) as made:
    if made.testzip() or any(made.read(f"Briareo/{file.relative_to(app).as_posix()}") != file.read_bytes() for file in files):
        raise SystemExit("What comes out of the zip is not what went in.")
print(f"{target}: {len(files)} files, {target.stat().st_size / 1e6:.1f} MB")
