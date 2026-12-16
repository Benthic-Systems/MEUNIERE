"""Crop the driver's own templates from ZEROSAIL evidence screenshots.

Templates are native 1024x768 crops of our own screenshots.  No FGO-py
template asset is copied: the FGO-py templates were consulted only as a
reference for where each UI element sits, as recorded in the 2026-12-16
offline test report.

Each crop is written as templates/<name>.png plus a row in
templates/PROVENANCE.tsv with the source screenshot, its hash, the crop
rect and the resulting size and hash.

Usage:
    python tools/build_templates.py
"""

import argparse
import hashlib
import os

import cv2

SURVEY = (r"E:\digitalis\part2\evidence\zerosail-rate-isolation"
          r"\workload-survey-20261216T063105Z")
MATCHED = r"E:\digitalis\part2\evidence\stage3matched"

# name, pool root, screenshot, crop rect (x1, y1, x2, y2), description
CROPS = (
    ("attack", SURVEY, r"battle\probe1-xe-battle1-wait2.png",
     (925, 606, 965, 640), "Attack button icon (attack-ready state)"),
    ("arts", SURVEY, r"battle\battle001-attack.png",
     (73, 538, 101, 554), "Arts colour label, card slot 0"),
    ("quick", SURVEY, r"battle\battle001-attack.png",
     (480, 538, 508, 554), "Quick colour label, card slot 2"),
    ("buster", SURVEY, r"battle\battle001-attack.png",
     (685, 538, 713, 554), "Buster colour label, card slot 3"),
    ("weak", MATCHED, r"counted\boot01-A\setup\15_cardphase_1x.png",
     (149, 392, 173, 407), "Weak overlay badge, card slot 0"),
    ("resist", SURVEY, r"battle\battle019-card2.png",
     (353, 386, 377, 401), "Resist overlay badge, card slot 1"),
)

HEADER = ("template\tfile\tsource_pool\tsource_screenshot\tsource_sha256"
          "\tcrop_x1\tcrop_y1\tcrop_x2\tcrop_y2\twidth\theight\tbytes\tsha256\n")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--templates", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates"))
    args = parser.parse_args()
    os.makedirs(args.templates, exist_ok=True)
    rows = []
    for name, root, rel, rect, description in CROPS:
        source = os.path.join(root, rel)
        image = cv2.imread(source, cv2.IMREAD_COLOR)
        if image is None:
            raise SystemExit("cannot read source screenshot %r" % source)
        x1, y1, x2, y2 = rect
        crop = image[y1:y2, x1:x2]
        if crop.shape[:2] != (y2 - y1, x2 - x1):
            raise SystemExit("crop %r outside %r" % (rect, source))
        target = os.path.join(args.templates, name + ".png")
        cv2.imwrite(target, crop, [cv2.IMWRITE_PNG_COMPRESSION, 9])
        rows.append({
            "template": name,
            "file": name + ".png",
            "source_pool": "survey" if root == SURVEY else "matched",
            "source_screenshot": source,
            "source_sha256": sha256_file(source),
            "crop_x1": x1, "crop_y1": y1, "crop_x2": x2, "crop_y2": y2,
            "width": crop.shape[1], "height": crop.shape[0],
            "bytes": os.path.getsize(target),
            "sha256": sha256_file(target),
            "description": description,
        })
        print("%-8s %-32s %dx%d %6d B %s  (%s)" % (
            name, rel, crop.shape[1], crop.shape[0],
            os.path.getsize(target), rows[-1]["sha256"][:16] + "...",
            description))
    provenance = os.path.join(args.templates, "PROVENANCE.tsv")
    with open(provenance, "w", encoding="ascii", newline="\n") as handle:
        handle.write(HEADER)
        for row in rows:
            handle.write("\t".join(str(row[key]) for key in (
                "template", "file", "source_pool", "source_screenshot",
                "source_sha256", "crop_x1", "crop_y1", "crop_x2", "crop_y2",
                "width", "height", "bytes", "sha256")) + "\n")
    print("wrote %r (%d templates)" % (provenance, len(rows)))


if __name__ == "__main__":
    main()
