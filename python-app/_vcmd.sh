wsl
-u
root
/home/crewjail/venv/bin/python
-c
import json, importlib
wanted = ['numpy', 'scipy', 'sklearn', 'pandas', 'matplotlib']
out = {}
for m in wanted:
    try:
        mod = importlib.import_module(m)
        out[m] = str(getattr(mod, '__version__', '?'))
    except Exception:
        out[m] = None
print(json.dumps(out))