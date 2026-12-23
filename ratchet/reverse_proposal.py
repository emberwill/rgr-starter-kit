"""Undo one previewed lint proposal while keeping its replay evidence."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entry", choices=("R002", "R003", "R004", "R005", "R006", "R007", "R008", "R009", "A001"))
    args = parser.parse_args()
    data = ROOT / f"ratchet/reversals/{args.entry}.json"
    lint = ROOT / "checks/rgr_lint.py"
    scratch = None
    try:
        changes = json.loads(data.read_text(encoding="utf-8"))
        source = lint.read_bytes().decode("utf-8")
        for change in changes:
            revised = change["after"]
            if source.count(revised) != 1:
                raise ValueError(f"{args.entry} cannot be located uniquely in {lint}")
            source = source.replace(revised, change["before"], 1)
        compile(source, str(lint), "exec")
        with NamedTemporaryFile(dir=lint.parent, delete=False) as stream:
            scratch = Path(stream.name)
            stream.write(source.encode("utf-8"))
        scratch.replace(lint)
    except (OSError, ValueError, SyntaxError) as exc:
        print(f"Reversal stopped: {exc}", file=sys.stderr)
        return 2
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
    print(f"Reversed {args.entry} in checks/rgr_lint.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
