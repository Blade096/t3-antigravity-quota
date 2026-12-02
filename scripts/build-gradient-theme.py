import base64
import io
import json
import re
from pathlib import Path
from typing import TypeAlias

from fontTools.colorLib.builder import buildCOLR, buildCPAL
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.otTables import PaintFormat
from fontTools.varLib.builder import buildVarData, buildVarRegionList, buildVarStore

RGBA: TypeAlias = tuple[float, float, float, float]
LOGO_COLORS: tuple[RGBA, ...] = (
    (66 / 255, 133 / 255, 244 / 255, 1.0),
    (140 / 255, 123 / 255, 209 / 255, 1.0),
    (52 / 255, 168 / 255, 83 / 255, 1.0),
)
FILL_PALETTE_INDEX = 2
BAR_FONT_SOURCE = re.compile(
    r'(font-family: "T3 Quota Bar (?:Dark|Light)";\s*'
    r'src: url\("data:font/woff;base64,)([^"]+)'
)


def _replace_bar_font(match: re.Match[str]) -> str:
    """Replace the fill layer with a variable gradient clipped to the quota."""
    font = TTFont(io.BytesIO(base64.b64decode(match[2])), recalcTimestamp=False)
    palette = [
        (color.red / 255, color.green / 255, color.blue / 255, color.alpha / 255)
        for color in font["CPAL"].palettes[0]
    ]
    stop_base = len(palette)
    palette.extend(LOGO_COLORS)
    font["CPAL"] = buildCPAL([palette])

    layers = font["COLR"].ColorLayers
    track = font["glyf"][next(iter(layers.values()))[0].name]
    axis = font["fvar"].axes[0]
    end_delta = round(
        (axis.maxValue - axis.defaultValue) * font["head"].unitsPerEm / 14
    )
    regions = buildVarRegionList([{axis.axisTag: (0, 1, 1)}], [axis.axisTag])
    # Gradient coordinates are packed in x0, y0, x1, y1, x2, y2 order.
    delta_items = [[0], [0], [end_delta], [0], [0], [0]]
    variation_store = buildVarStore(
        regions, [buildVarData([0], delta_items, optimize=False)]
    )
    gradient = {
        "Format": PaintFormat.PaintVarLinearGradient,
        "ColorLine": {
            "Extend": "pad",
            "ColorStop": [
                {
                    "StopOffset": offset,
                    "PaletteIndex": stop_base + i,
                    "Alpha": 1,
                    "VarIndexBase": 0xFFFFFFFF,
                }
                for i, offset in enumerate((0.0, 0.5, 1.0))
            ],
        },
        "x0": track.xMin,
        "y0": track.yMin,
        "x1": track.xMax,
        "y1": track.yMin,
        "x2": track.xMin,
        "y2": track.yMax,
        "VarIndexBase": 0,
    }
    color_glyphs = {
        name: {
            "Format": PaintFormat.PaintColrLayers,
            "Layers": [
                {
                    "Format": PaintFormat.PaintGlyph,
                    "Glyph": layer.name,
                    "Paint": gradient
                    if layer.colorID == FILL_PALETTE_INDEX
                    else {
                        "Format": PaintFormat.PaintSolid,
                        "PaletteIndex": layer.colorID,
                        "Alpha": 1,
                    },
                }
                for layer in glyph_layers
            ],
        }
        for name, glyph_layers in layers.items()
    }
    font["COLR"] = buildCOLR(
        color_glyphs,
        version=1,
        glyphMap=font.getReverseGlyphMap(),
        varStore=variation_store,
    )
    payload = io.BytesIO()
    font.save(payload)
    return match[1] + base64.b64encode(payload.getvalue()).decode("ascii")


def main() -> None:
    """Build the gradient variant from the generated native-look theme."""
    themes = Path(__file__).resolve().parents[1] / "themes"
    source = themes / "t3-native-antigravity.json"
    theme = json.loads(source.read_text(encoding="utf-8"))
    theme["css"], replaced = BAR_FONT_SOURCE.subn(_replace_bar_font, theme["css"])
    if replaced != 2:
        raise ValueError(f"Expected two native bar fonts, found {replaced}")
    theme["name"] = "T3 Default - Antigravity (native gradient)"
    output = themes / "t3-native-antigravity-gradient.json"
    output.write_text(
        json.dumps(theme, indent=2) + "\n", encoding="ascii", newline="\n"
    )
    print(output)


if __name__ == "__main__":
    main()
