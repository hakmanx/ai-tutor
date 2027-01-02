.PHONY: demo test-demo stop-demo backup-demo restore-demo
PYTHON ?= python3
demo:
	@$(PYTHON) run.py start
stop-demo:
	@$(PYTHON) run.py stop
test-demo:
	@$(PYTHON) -m unittest discover -v
backup-demo:
	@$(PYTHON) run.py backup
restore-demo:
	@$(PYTHON) run.py restore

.PHONY: erase-demo
erase-demo:
	@$(PYTHON) run.py erase

.PHONY: retry-demo test-a06
retry-demo:
	@$(PYTHON) run.py retry
test-a06:
	@$(PYTHON) -m unittest -v test_outbox

.PHONY: test-school
test-school:
	@$(PYTHON) -m unittest -v test_school
