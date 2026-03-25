# Developer shortcuts (no business logic; replay is offline).
.PHONY: test replay debug explain outputs clean-out

test:
	pytest -q

replay:
	python main.py --replay data/golden/geopolitics_small.json

debug:
	python main.py --replay data/golden/geopolitics_small.json --debug

explain:
	python main.py --replay data/golden/geopolitics_small.json --debug --explain

outputs:
	python main.py --replay data/golden/geopolitics_small.json --debug --explain --run-report data/out/run_report.json --metrics-out data/out/metrics.json

clean-out:
	rm -rf data/out
