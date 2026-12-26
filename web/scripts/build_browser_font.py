"""Noto Sans KR Bold에 ℤ를 보완한 Paddie Sans를 빌드한다."""

from pathlib import Path

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont


def _static(path: Path, axes: dict) -> TTFont:
    font = TTFont(path, recalcTimestamp=False)
    return instantiateVariableFont(font, axes, inplace=False, optimize=True)


def _add_z(target: TTFont, source: TTFont) -> None:
    source_name = source.getBestCmap()[0x2124]
    glyphs = source.getGlyphSet()
    recorded = DecomposingRecordingPen(glyphs)
    glyphs[source_name].draw(recorded)
    scale = target["head"].unitsPerEm / source["head"].unitsPerEm
    pen = TTGlyphPen(None)
    recorded.replay(TransformPen(pen, (scale, 0, 0, scale, 0, 0)))
    name = "paddieDoubleStruckZ"
    order = tuple(target.getGlyphOrder())
    glyph = pen.glyph()
    target["glyf"][name] = glyph
    glyph.recalcBounds(target["glyf"])
    advance, bearing = source["hmtx"][source_name]
    target["hmtx"][name] = (round(advance * scale), round(bearing * scale))
    if "vmtx" in target:
        base = target.getBestCmap()[ord("Z")]
        height, top = target["vmtx"][base]
        target["vmtx"][name] = (height, top + target["glyf"][base].yMax - glyph.yMax)
    target.setGlyphOrder([*order, name])
    for table in target["cmap"].tables:
        if table.isUnicode() and table.format != 14:
            table.cmap[0x2124] = name
    target["OS/2"].recalcUnicodeRanges(target)


def _rename(font: TTFont, source: TTFont) -> None:
    copyrights = [font["name"].getDebugName(0), source["name"].getDebugName(0)]
    names = {
        0: "\n".join(dict.fromkeys(filter(None, copyrights))),
        1: "Paddie Sans", 2: "Bold", 3: "PaddieSans-Bold-1.0",
        4: "Paddie Sans Bold", 5: "Version 1.000", 6: "PaddieSans-Bold",
        7: "Paddie Sans is derived from Noto Sans KR and Noto Sans.",
        16: "Paddie Sans", 17: "Bold", 18: "Paddie Sans Bold", 25: "PaddieSans",
    }
    for record in list(font["name"].names):
        if record.nameID in names:
            font["name"].setName(names[record.nameID], record.nameID, record.platformID, record.platEncID, record.langID)
    for key, value in names.items():
        font["name"].setName(value, key, 3, 1, 0x409)
    font["head"].modified = font["head"].created
    if "DSIG" in font:
        del font["DSIG"]


def build_font(folder: Path) -> Path:
    output = folder / "PaddieSans.ttf"
    target = _static(folder / "NotoSansKR.ttf", {"wght": 700})
    source = _static(folder / "NotoSans.ttf", {"wght": 700, "wdth": 100})
    _add_z(target, source)
    _rename(target, source)
    target.save(output)
    checked = TTFont(output)
    if not all(ord(char) in checked.getBestCmap() for char in "한글αℤ"):
        raise ValueError("브라우저 글꼴의 글리프가 누락됐습니다.")
    checked.close()
    source.close()
    target.close()
    return output
