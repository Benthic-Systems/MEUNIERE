"""Shared fixtures for the labelled offline replay tests and selftest."""

import csv
import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEMPLATES = str(REPO / "templates")

DEFAULT_LABELLED_TSV = (
    r"E:\digitalis\part2\evidence\zerosail-rate-isolation"
    r"\fgo-py-template-test-20261216T075415Z\selection.tsv")
LABELLED_TSV = os.environ.get("ZEROSAIL_LABELLED_TSV", DEFAULT_LABELLED_TSV)

# Frames visually labelled in the 2026-12-16 offline test as carrying a
# weak badge above every card.  Used for descriptive overlay reporting.
WEAK_FILES = (
    r"battle\battle001-attack.png",
    r"counted\boot01-A\setup\15_cardphase_1x.png",
    r"counted\boot02-B-rep1\setup\15_cardphase_1x.png",
    r"counted\boot03-B\setup\15_cardphase_1x.png",
    r"counted\boot04-A\setup\15_cardphase_1x.png",
    r"counted\boot05-B-rep1\setup\15_cardphase_1x.png",
    r"counted\boot06-A\setup\15_cardphase_1x.png",
    r"counted\boot07-A\setup\15_cardphase_1x.png",
    r"counted\boot08-B\setup\15_cardphase_1x.png",
    r"pilot-A-1024\setup\16-cardphase-1x.png",
    r"pilot-B-1024\setup\17-cardphase-1x.png",
)


def labelled_available():
    return os.path.exists(LABELLED_TSV)


def read_selection(path=None):
    """Read selection.tsv rows (pool, category, file_relpath, abs_path, sha256...)."""
    path = path or LABELLED_TSV
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def read_card_gt():
    """Map pool-relative frame path to ([5 colour labels], gt_source)."""
    out = {}
    path = REPO / "tests" / "labelled_cards.tsv"
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            out[row["file_relpath"]] = (
                [row["slot%d" % i] for i in range(5)], row["gt_source"])
    return out
