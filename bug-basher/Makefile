# make check                                       every check
# make check CASE=containment                      nine escape attempts
# make check CASE=containment WITHOUT=wheels-only  the same, minus one protection
# make check CASE=controls                         remove each protection in turn
# make check CASE=commands                         probe and prepare
CASES := containment controls commands
CASE ?= $(CASES)
UNKNOWN := $(filter-out $(CASES),$(CASE))
ifneq ($(UNKNOWN),)
$(error unknown CASE "$(UNKNOWN)"; use one of: $(CASES))
endif

.PHONY: check image $(CASES)

check: $(CASE)

image:
	python3 scripts/sandbox.py

containment: image
	python3 tests/containment.py $(if $(WITHOUT),--without $(WITHOUT))

controls: image
	python3 tests/containment.py --each

commands: image
	python3 tests/test_commands.py
