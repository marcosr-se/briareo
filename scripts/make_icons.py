"""Draw the Dock icons and the .icns file from the SVGs. Only needed when a drawing changes."""

import subprocess
import tempfile
from pathlib import Path

import AppKit

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "src/briareo/web"


def draw(svg: Path, png: Path, size: int) -> None:
    image = AppKit.NSImage.alloc().initWithContentsOfFile_(str(svg))
    bitmap = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap))
    # macOS icons leave a margin of about 10 % on each side.
    margin = size * 100 / 1024
    image.drawInRect_(AppKit.NSMakeRect(margin, margin, size - 2 * margin, size - 2 * margin))
    AppKit.NSGraphicsContext.restoreGraphicsState()
    bitmap.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(png), True)


draw(WEB / "logo.svg", WEB / "dock.png", 512)
draw(WEB / "alert.svg", WEB / "dock-alert.png", 512)
with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
    for size in (16, 32, 128, 256, 512):
        draw(WEB / "logo.svg", Path(folder) / f"icon_{size}x{size}.png", size)
        draw(WEB / "logo.svg", Path(folder) / f"icon_{size}x{size}@2x.png", size * 2)
    subprocess.run(["iconutil", "-c", "icns", folder, "-o", str(ROOT / "assets/Briareo.icns")], check=True)
