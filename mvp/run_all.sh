#!/usr/bin/env bash
set -e
python -m qbank.ingest sample.pdf --db questions.db --work work --engine "${1:-rapidocr}"
rm -rf assets && cp -r work/assets .
python -m qbank.generate blueprints/std1_mixed_20.yaml --db questions.db \
       --out out/paper.pdf --key out/answer_key.pdf
python verify/score.py questions.db verify/ground_truth.json
