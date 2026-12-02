# Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
keptproof validate --config fixtures/demo.yaml
keptproof run --out runs/demo          # exits 1: some demo variants fail on purpose
keptproof verify runs/demo
```

`run` prints one line per target and exits with the worst decision. Open `runs/demo/report.en.html`
or `report.he.html` in a browser. No network access is needed.

A release comparison:

```bash
keptproof run --config fixtures/v1.yaml --out runs/v1     # exit 1: the transcript is passed on
keptproof run --config fixtures/v2.yaml --out runs/v2     # exit 0
keptproof compare --base runs/v1 --candidate runs/v2 --out runs/compare.json
```

Connecting a test environment: [adapters.md](adapters.md) and [data-handling.md](data-handling.md).
Writing scenarios: [clinical-review.md](clinical-review.md).
