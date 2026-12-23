# Recipe for the app, on macOS and on Windows: uv run pyinstaller --noconfirm Briareo.spec
import sys
import tomllib
from importlib.metadata import distribution, packages_distributions
from pathlib import Path

WINDOWS = sys.platform == "win32"
version = tomllib.loads(Path(SPECPATH, "pyproject.toml").read_text())["project"]["version"]
# Signed by nobody ("-"), but with the hardened runtime: no other program can put its code in it.
signature = {} if WINDOWS else {"codesign_identity": "-", "entitlements_file": str(Path(SPECPATH, "assets", "entitlements.plist"))}

analysis = Analysis(
    ["src/briareo/__main__.py"],
    pathex=["src"],
    datas=[("src/briareo/web", "briareo/web"), ("src/briareo/shell", "briareo/shell"), ("src/briareo/opencode", "briareo/opencode")],
    hiddenimports=["briareo.window", "briareo.agents"],
)
pyz = PYZ(analysis.pure)


def licenses():
    """Those of all that goes inside the app, which have to go with it."""
    folder = Path(workpath, "licenses")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Python.txt").write_text(Path(sys.base_prefix, *([] if WINDOWS else ["lib", f"python{sys.version_info[0]}.{sys.version_info[1]}"]), "LICENSE.txt").read_text("utf-8"), "utf-8")
    for file in [Path(SPECPATH, "LICENSE"), *Path(SPECPATH, "assets", "licenses").glob("*.txt"),
                 *(Path(SPECPATH, "assets", "licenses", "windows").glob("*.txt") if WINDOWS else [])]:
        (folder / ("Briareo.txt" if file.name == "LICENSE" else file.name)).write_text(file.read_text("utf-8"), "utf-8")
    owners, inside = packages_distributions(), {name.partition(".")[0] for name, *_ in analysis.pure}
    for name in sorted({owner for module in inside for owner in owners.get(module, []) if owner != "briareo"}):
        package = distribution(name)
        texts = [file.locate().read_text("utf-8") for file in package.files or [] if "licen" in file.name.lower() or "copying" in file.name.lower()]
        # Some only say which one it is.
        texts = texts or [package.metadata["License-Expression"] or package.metadata["License"] or ""]
        if not any(texts):
            raise SystemExit(f"What is the license of {name}?")
        source = package.metadata["Home-page"] or ", ".join(package.metadata.get_all("Project-URL") or [])
        (folder / f"{name}.txt").write_text("\n\n".join([f"{name} {package.version}\n{source}", *texts]), "utf-8")
    return [(f"licenses/{file.name}", str(file), "DATA") for file in folder.iterdir()]


def about(name):
    """What Windows shows in the properties of each program."""
    from PyInstaller.utils.win32 import versioninfo as v

    numbers = (*map(int, version.split(".")), 0)
    texts = {"ProductName": "Briareo", "FileDescription": name, "ProductVersion": version, "FileVersion": version, "OriginalFilename": f"{name}.exe"}
    return v.VSVersionInfo(ffi=v.FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
        v.StringFileInfo([v.StringTable("040904B0", [v.StringStruct(*one) for one in texts.items()])]),
        v.VarFileInfo([v.VarStruct("Translation", [0x409, 1200])])])


def program(name, console):
    if WINDOWS:
        signature.update(icon="src/briareo/web/briareo.ico", version=about(name))
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, console=console, **signature)


files = COLLECT(program("Briareo", False), program("briareo-hook", True), analysis.binaries, analysis.datas + licenses(), name="Briareo")
if WINDOWS:
    # Windows marks what is downloaded, and without this .NET would not load the parts that carry the mark.
    Path(files.name, "Briareo.exe.config").write_text(
        '<?xml version="1.0"?>\n<configuration><runtime><loadFromRemoteSources enabled="true"/></runtime></configuration>\n')
app = None if WINDOWS else BUNDLE(
    files,
    name="Briareo.app",
    icon="assets/Briareo.icns",
    bundle_identifier="io.github.marcosr-se.briareo",
    version=version,
    info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "13.3",  # xterm.js needs the WebKit of Safari 16.4
                "NSAppleEventsUsageDescription": "A program that you or an agent run in Briareo wants to control another app."},
)
