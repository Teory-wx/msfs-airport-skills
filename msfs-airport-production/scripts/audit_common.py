"""Shared JSON reporting. Standard Python 3.10+ or Blender's bundled Python."""
from collections import Counter
import json
import math
from pathlib import Path
import sys


class Report:
    def __init__(self, scope):
        self.data = {"scope": scope}
        self.counts = {"errors": Counter(), "review": Counter()}
        self.examples = []

    def add(self, code, detail, *, review=False):
        category = "review" if review else "errors"
        self.counts[category][code] += 1
        if self.counts[category][code] <= 5 and len(self.examples) < 100:
            self.examples.append(dict(level=category, code=code, detail=str(detail)[:550]))

    def finish(self, path=None):
        rc = int(bool(self.counts["errors"]))
        state = "fail" if rc else ("review" if self.counts["review"] else "checked")
        self.data.update(result=state, **self.counts, examples=self.examples)
        data = json.dumps(self.data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if path:
            # Never truncate a source file, symlink target or an earlier proof.
            with Path(path).open("x", encoding="utf-8", newline="\n") as fp:
                fp.write(data)
            print(f"{state}  {path}")
        else:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(encoding="utf-8")
            print(data, end="")
        return rc


def number(value):
    if isinstance(value, (bool, str)):
        raise ValueError(f"Expected a number, received {value!r}")
    n = float(value)
    if not math.isfinite(n):
        raise ValueError(f"Non-finite value {value!r}")
    return n


def load_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r} in {path}")
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def run(entrypoint):
    try:
        return entrypoint()
    except (OSError, KeyError, ValueError, TypeError, IndexError, OverflowError) as exc:
        print(f"Cannot finish audit ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2
