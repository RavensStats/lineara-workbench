# Linear A Workbench

A web workbench for reading and editing Linear A inscriptions: read a tablet's signs with a trained
model, correct the boxes, and build a shared, citable edition with colleagues.

This repository is a copy of the Linear A workbench built by ASE Group 3 (see
[CREDITS.md](CREDITS.md)), maintained separately from the team repository. A sister project,
[runes-workbench](https://github.com/RavensStats/runes-workbench), adapts the same code to runic
inscriptions.

## What it does

- a two-stage reader (a detector, then a classifier with a nearest-neighbour vote and a sign
  comparer), with a benchmark harness and a fixed train/validation/test split per tablet;
- a box editor with history, comments and sharing;
- editions: compare, merge, releases, votes, citation and export;
- discussions, mentions, notifications and work queues.

The trained reader and the corpus data come from this repository's own immutable releases
(`lineara-reader-v2`, `lineara-corpus-v1`); `scripts/fetch_models.py` and `scripts/fetch_corpus.py`
download them and check every file against `scripts/release_manifest.json`.

## Run it

The setup, data, training, benchmark and test instructions are in
[docs/ORIGINAL_README.md](docs/ORIGINAL_README.md), from "1. Requirements".

## Licence

The code is MIT ([LICENSE](LICENSE)). The Linear A data and some dependencies have their own
licences, listed in [NOTICE.md](NOTICE.md).
