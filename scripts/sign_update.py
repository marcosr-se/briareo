"""Sign the downloads of a version, so that Briareo can install it by itself. Only its author can.

uv run python scripts/sign_update.py 1.2.0 folder-with-the-zips key.pem < password

It leaves update.json in that folder, which goes with the zips. The key is not in the repository.
"""

import base64
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
from briareo import signed

version, folder, key = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
files = {kind: (folder / f"Briareo-v{version}-{kind}.zip").read_bytes() for kind in signed.KINDS}
text = signed.write(version, files)
(folder / "update.txt").write_bytes(signed.PURPOSE + text)
try:
    signature = subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-sign", key, "-passin", "stdin", str(folder / "update.txt")],
                               stdin=sys.stdin, stdout=subprocess.PIPE, check=True).stdout
finally:
    (folder / "update.txt").unlink()
whole = base64.b64encode(signature) + b"\n" + text
if any(signed.read(whole, version, kind) is None for kind in signed.KINDS):
    raise SystemExit("Briareo would not take it: it is not the key that it knows.")
(folder / "update.json").write_bytes(whole)
print(text.decode())
