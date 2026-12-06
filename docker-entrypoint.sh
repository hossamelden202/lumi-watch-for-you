#!/bin/sh
# Point the dynamic linker at the pip-installed CUDA libraries (only present in the GPU build).
LIBS=$(python - <<'PY'
import importlib
paths = []
for m in ("nvidia.cublas.lib", "nvidia.cudnn.lib"):
    try:
        paths += list(importlib.import_module(m).__path__)
    except Exception:
        pass
print(":".join(paths))
PY
)
if [ -n "$LIBS" ]; then export LD_LIBRARY_PATH="$LIBS:${LD_LIBRARY_PATH:-}"; fi
exec "$@"
