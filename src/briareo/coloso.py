"""El coloso dibujado con medios bloques: cada carácter son dos píxeles."""

from __future__ import annotations

from rich.style import Style
from rich.text import Text

COLORS = {"G": "#2BD46F", "m": "#1E8A4A", "d": "#14532F", "l": "#D6F5E3", "o": "#FFB454"}

# Mitad izquierda y columna central; la derecha es su reflejo.
_WATCH = """
....GG......
....GG..GGGG
GG..mm..GGGG
GG..mm..GGGG
dd...mm.GGGG
dd...mm.GGGG
ddd...mmGGGG
.dddd..mm.GG
...dddddmGGG
....dGGGGGGG
...GGGGGGGGG
...GGGGGGGGG
ddGGGdd.mmGG
d.GGG.d.m.GG
d.....d.m...
d.....d.m...
d.....d.m...
d.....d.m...
d.....d.m...
d.....d.m...
""".split()

_ALERT = """
............
........GGGG
..mmmmm.GGGG
..mmmmm.GGGG
..mmmmm.GGGG
..mmmmm.GGGG
..mmmmm.GGGG
GGmmmmm...GG
GG...mmGGGGG
mm..GGGGGGGG
mmmmGGGGGGGG
GG.mGGGGGGGG
GG..GGGG...G
ddddGGGGGGGG
.dddGGGGGGG.
....GGGGGGG.
....GGGGGGG.
....GGGGGGG.
....GGGGGGG.
....GGGGGGG.
""".split()


def _mirror(half: list[str]) -> list[list[str]]:
    return [list(row + row[-2::-1]) for row in half]


def _prompt(grid: list[list[str]], x: int, y: int, color: str) -> None:
    """Dibuja un >_ pequeño."""
    for dx, dy in ((0, 0), (1, 1), (0, 2), (3, 2), (4, 2)):
        grid[y + dy][x + dx] = color


def _watch() -> list[list[str]]:
    grid = _mirror(_WATCH)
    _prompt(grid, 9, 2, ".")
    for x in (1, 9, 17):
        _prompt(grid, x, 15, "l")
    return grid


def _alert() -> list[list[str]]:
    grid = _mirror(_ALERT)
    _prompt(grid, 9, 2, ".")
    for x, y in ((3, 3), (4, 4), (3, 5)):
        grid[y][x] = "."
    for row in grid[2:8]:
        row[16:21] = "ooooo"
    for y in (3, 4, 6):
        grid[y][18] = "."
    return grid


def _render(grid: list[list[str]]) -> Text:
    text = Text(no_wrap=True)
    for upper, lower in zip(grid[::2], grid[1::2], strict=True):
        for top, bottom in zip(upper, lower, strict=True):
            if top == "." and bottom == ".":
                text.append(" ")
            elif top == ".":
                text.append("▄", Style(color=COLORS[bottom]))
            else:
                text.append("▀", Style(color=COLORS[top], bgcolor=COLORS.get(bottom)))
        text.append("\n")
    text.right_crop(1)
    return text


WATCHING = _render(_watch())
ALERT = _render(_alert())
