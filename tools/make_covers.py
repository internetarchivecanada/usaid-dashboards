"""Tile covers (1200x630) for the USAID dashboard rebuilds, in the same layout as the other USAID rebuild covers.

    python3 tools/make_covers.py <shots dir> <out dir>

<shots dir> holds screenshots of the rebuilt sites (headless Chrome, 1280 wide) and pdf/*.png, first pages of saved
reports. The red footer text says what each original address does now (checked by DNS lookup on 2026-11-30).
"""
import glob, os, sys
from PIL import Image, ImageDraw, ImageFont

NAVY, BAND, BG, INK, GREY, RED = (2, 41, 108), (242, 239, 230), (253, 252, 247), (30, 30, 30), (87, 86, 84), (168, 18, 48)
SERIF = "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"
SANS = "/System/Library/Fonts/Helvetica.ttc"


def font(path, size, index=0):
    return ImageFont.truetype(path, size, index=index)


def wrap(d, text, f, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= width:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + [cur]


def frame(im, w, h, top=0):
    """Fit an image to w x h: scale to width, crop from `top` (a fraction of the height), grey border."""
    im = im.convert("RGB")
    s = max(w / im.width, h / im.height)  # cover the frame without stretching
    im = im.resize((max(w, round(im.width * s)), max(h, round(im.height * s))), Image.LANCZOS)
    x = (im.width - w) // 2
    y = min(int(top * im.height), im.height - h)
    im = im.crop((x, y, x + w, y + h))
    out = Image.new("RGB", (w + 2, h + 2), (200, 200, 200))
    out.paste(im, (1, 1))
    return out


def cover(path, kicker, headline, sub, tiles, cols, footer_left, footer_red):
    W, H = 1200, 630
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 14), fill=NAVY)
    d.rectangle((0, 14, W, 44), fill=BAND)
    d.line((0, 44, W, 44), fill=(225, 222, 212))
    fk, fh, fs, ff = font(SANS, 16, 1), font(SERIF, 42), font(SANS, 19), font(SANS, 16, 1)
    y = 82
    for line in wrap(d, kicker.upper(), fk, 330):
        d.text((56, y), line, font=fk, fill=GREY)
        y += 22
    y += 22
    for line in wrap(d, headline, fh, 340):
        d.text((56, y), line, font=fh, fill=INK)
        y += 54
    y += 10
    for line in wrap(d, sub, fs, 330):
        d.text((56, y), line, font=fs, fill=GREY)
        y += 30
    # image grid, right side: x 531..1152, y 83..524
    gx0, gx1, gy0, gy1, gap = 531, 1152, 83, 524, 8
    rows = (len(tiles) + cols - 1) // cols
    tw = (gx1 - gx0 - gap * (cols - 1)) // cols - 2
    th = (gy1 - gy0 - gap * (rows - 1)) // rows - 2
    for k, (img, top) in enumerate(tiles):
        x = gx0 + (k % cols) * (tw + 2 + gap)
        yy = gy0 + (k // cols) * (th + 2 + gap)
        im.paste(frame(Image.open(img), tw, th, top), (x, yy))
    d.rectangle((56, 555, 1152, 557), fill=NAVY)
    d.text((56, 577), footer_left, font=ff, fill=GREY)
    d.text((56 + d.textlength(footer_left, font=ff), 577), footer_red, font=ff, fill=RED)
    t = "INTERNET ARCHIVE"
    d.text((1152 - d.textlength(t, font=ff), 577), t, font=ff, fill=GREY)
    im.save(path, quality=88)


def main(shots, out):
    s = lambda n: os.path.join(shots, n)
    pdf = lambda pre: sorted(glob.glob(os.path.join(shots, "pdf", pre + "*.png")))
    gone = "ADDRESS NO LONGER RESOLVES (CHECKED NOV 30, 2026)"
    rm = pdf("rm_")
    cover(os.path.join(out, "usaid-roadmaps-cover.jpg"), "Country Roadmaps",
          "USAID’s Country Roadmaps, rebuilt",
          "Commitment and capacity scores for 104 to 119 countries a year, fiscal years 2022 to 2025, with every indicator and 3,255 roadmap PDFs",
          [(s("rm_home.png"), 0.07), (s("rm_country.png"), 0.07), (rm[0], 0.0), (rm[1], 0.0)], 2, "ROADMAPS.USAID.GOV · ", gone)
    cover(os.path.join(out, "usaid-results-cover.jpg"), "Dollars to Results",
          "USAID’s Dollars to Results, rebuilt",
          "What USAID disbursed in 188 countries, fiscal years 2014 to 2023, and the 28,398 results it reported, by country and sector",
          [(s("rs_home.png"), 0.07), (s("rs_country.png"), 0.07), (s("rs_sector.png"), 0.07), (s("rs_countries.png"), 0.07)], 2,
          "RESULTS.USAID.GOV · ", gone)
    idp = pdf("id_")
    cover(os.path.join(out, "usaid-idea-cover.jpg"), "IDEA: International Data and Economic Analysis",
          "USAID’s IDEA, rebuilt",
          "24,658 development indicators described, 244 countries, and 431 reports and files, with the country data that was saved",
          [(s("id_home.png"), 0.07), (s("id_country.png"), 0.07), (idp[0], 0.0), (idp[1], 0.0)], 2, "IDEA.USAID.GOV · ", gone)


if __name__ == "__main__":
    main(*sys.argv[1:3])
