"""Code 128 (set B) barcodes for booking references, drawn without any package.

A Code 128 symbol is a row of bars and spaces whose widths (1-4 "modules")
encode the text. Any standard barcode scanner or phone scanner app reads it.

    code128_runs("H5-7Q2KX9LMA") -> [(True, 2), (False, 1), (True, 1), ...]
                                     (is_bar, width in modules), quiet zones not included

The ticket draws the runs as an SVG (partials/booking/ticket.html); the email
draws them as table cells, because Gmail and Outlook do not show SVG.
"""

# Bar/space width patterns for values 0-106 (106 = stop, which has 7 runs).
_PATTERNS = (
    "212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 "
    "221312 231212 112232 122132 122231 113222 123122 123221 223211 221132 "
    "221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 "
    "212123 212321 232121 111323 131123 131321 112313 132113 132311 211313 "
    "231113 231311 112133 112331 132131 113123 113321 133121 313121 211331 "
    "231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 "
    "314111 221411 431111 111224 111422 121124 121421 141122 141221 112214 "
    "112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 "
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 "
    "214121 412121 111143 111341 131141 114113 114311 411113 411311 113141 "
    "114131 311141 411131 211412 211214 211232 2331112"
).split()

START_B = 104
STOP = 106


def code128_values(text):
    """Symbol values: start B, the characters, the checksum, stop."""
    if not text or any(not 32 <= ord(ch) <= 126 for ch in text):
        raise ValueError("Code 128 set B needs printable ASCII text.")
    data = [ord(ch) - 32 for ch in text]
    checksum = (START_B + sum(i * v for i, v in enumerate(data, start=1))) % 103
    return [START_B, *data, checksum, STOP]


def code128_runs(text):
    """[(is_bar, width)] for the whole symbol, starting and ending with a bar."""
    runs = []
    for value in code128_values(text):
        for i, width in enumerate(_PATTERNS[value]):
            runs.append((i % 2 == 0, int(width)))
    return runs


def barcode_svg_data(text, module=2, height=56, quiet=10):
    """Bars as (x, width) in pixels, plus the total width, for the ticket SVG."""
    x = quiet * module
    bars = []
    for is_bar, width in code128_runs(text):
        if is_bar:
            bars.append((x, width * module))
        x += width * module
    return {"bars": bars, "width": x + quiet * module, "height": height}
