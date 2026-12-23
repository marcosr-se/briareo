# Recipe for the macOS app: uv run pyinstaller --noconfirm Briareo.spec
import tomllib
from pathlib import Path

version = tomllib.loads(Path(SPECPATH, "pyproject.toml").read_text())["project"]["version"]
# Signed by nobody ("-"), but with the hardened runtime: no other program can put its code in it.
signature = {"codesign_identity": "-", "entitlements_file": str(Path(SPECPATH, "assets", "entitlements.plist"))}

analysis = Analysis(
    ["src/briareo/__main__.py"],
    pathex=["src"],
    datas=[("src/briareo/web", "briareo/web"), ("src/briareo/shell", "briareo/shell"), ("src/briareo/opencode", "briareo/opencode")],
    hiddenimports=["briareo.window", "briareo.agents"],
)
pyz = PYZ(analysis.pure)


def program(name, console):
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, console=console, **signature)


files = COLLECT(program("Briareo", False), program("briareo-hook", True), analysis.binaries, analysis.datas, name="Briareo")
app = BUNDLE(
    files,
    name="Briareo.app",
    icon="assets/Briareo.icns",
    bundle_identifier="io.github.marcosr-se.briareo",
    version=version,
    info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "13.0",
                "NSAppleEventsUsageDescription": "A program that you or an agent run in Briareo wants to control another app."},
)
