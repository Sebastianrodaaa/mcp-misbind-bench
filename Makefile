PYTHON ?= .venv/bin/python
MODEL_DIR ?= .model
LLAMA_DIR ?= .model/llama.cpp
LLAMA_SERVER ?= $(LLAMA_DIR)/build/bin/llama-server
CMAKE ?= cmake
EVAL_ARGS ?=

.PHONY: dry-run model llama eval repro banner
dry-run:
	$(PYTHON) -m unittest discover -s tests -v

model:
	$(PYTHON) -m misbind.assets model --models-dir "$(MODEL_DIR)"

llama:
	$(PYTHON) -m misbind.assets llama --llama-dir "$(LLAMA_DIR)" --server "$(LLAMA_SERVER)" --cmake "$(CMAKE)"

eval:
	$(MAKE) model llama
	$(PYTHON) -m misbind.runner eval --start-server --server "$(LLAMA_SERVER)" --models-dir "$(MODEL_DIR)" $(EVAL_ARGS)
	$(MAKE) repro

repro:
	OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 $(PYTHON) -m scripts.plots

banner:
	OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 $(PYTHON) -m scripts.banner
