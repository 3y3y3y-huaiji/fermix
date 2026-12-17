PYTHON ?= python3

.PHONY: all fermix-native fcore_to_x86_64 clean

all: fermix-native fcore_to_x86_64

fermix-native:
	$(PYTHON) build.py --out fermix-native --n1-out fcore_to_x86_64

fcore_to_x86_64: fermix-native

clean:
	rm -f fermix-native fcore_to_x86_64
