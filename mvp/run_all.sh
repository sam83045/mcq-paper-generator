#!/usr/bin/env bash
# Run this from the REPO ROOT, not from inside mvp/ - qbank/ was promoted
# out of mvp/ to the repo root once the production platform (app/) started
# reusing it. See docs/architecture.md. This script still reproduces the
# original MVP measurement exactly; only the paths changed.
set -e
python -m qbank.ingest mvp/sample.pdf --db mvp/questions.db --work mvp/work --engine "${1:-rapidocr}"
rm -rf mvp/assets && cp -r mvp/work/assets mvp/assets
python -m qbank.generate mvp/blueprints/std1_mixed_20.yaml --db mvp/questions.db \
       --out mvp/out/paper.pdf --key mvp/out/answer_key.pdf
python mvp/verify/score.py mvp/questions.db mvp/verify/ground_truth.json
