# Recipe for the macOS app: uv run pyinstaller --noconfirm Briareo.spec
analysis = Analysis(
    ["src/briareo/__main__.py"],
    pathex=["src"],
    datas=[("src/briareo/web", "briareo/web"), ("src/briareo/shell", "briareo/shell"), ("src/briareo/opencode", "briareo/opencode")],
    hiddenimports=["briareo.window", "briareo.agents"],
)
pyz = PYZ(analysis.pure)


def program(name, console):
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, console=console)


files = COLLECT(program("Briareo", False), program("briareo-hook", True), analysis.binaries, analysis.datas, name="Briareo")
app = BUNDLE(
    files,
    name="Briareo.app",
    icon="assets/Briareo.icns",
    bundle_identifier="io.github.marcosr-se.briareo",
    version="0.5.0",
    info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "13.0"},
)
