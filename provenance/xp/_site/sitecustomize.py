"""Loaded by every Python process that `xp run` starts (this dir is put on PYTHONPATH): records what argparse parsed,
so a run's options land in its manifest (`params`) even when the script has no YAML config.

Stdlib only, never raises, and does nothing outside `xp run` (<PREFIX>_CAPTURE_ARGS unset; the runner sets
XP_ENV_PREFIX to the project's prefix). Each process records at most its first few parses into
$<PREFIX>_RUN_DIR/args.jsonl. Parses by the config module's pre-parser (prog `*-config-pre`) are skipped.
"""
import os

# The project's env prefix: set by the runner; else (a script that sets <PREFIX>_CAPTURE_ARGS itself) found by name.
_P = os.environ.get("XP_ENV_PREFIX") or next((k[:-len("_CAPTURE_ARGS")] for k, v in os.environ.items()
                                              if k.endswith("_CAPTURE_ARGS") and v == "1"), "XP")
if os.environ.get(_P + "_CAPTURE_ARGS") == "1" and os.environ.get(_P + "_RUN_DIR"):
    try:
        import argparse
        import json
        import sys

        _orig = argparse.ArgumentParser.parse_known_args
        _count = [0]

        def _parse_known_args(self, args=None, namespace=None):
            ns, rest = _orig(self, args, namespace)
            try:
                if not str(self.prog).endswith("-config-pre") and _count[0] < 3:
                    _count[0] += 1
                    vals = {k: v for k, v in vars(ns).items() if k not in ("config", "set_")}
                    rec = {"pid": os.getpid(), "prog": self.prog, "argv": sys.argv,
                           "args": json.loads(json.dumps(vals, default=str))}
                    with open(os.path.join(os.environ[_P + "_RUN_DIR"], "args.jsonl"), "a") as f:
                        f.write(json.dumps(rec) + "\n")
            except Exception:
                pass
            return ns, rest

        argparse.ArgumentParser.parse_known_args = _parse_known_args
    except Exception:
        pass
