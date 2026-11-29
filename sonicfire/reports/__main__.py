import sys

from . import generate_all


def main(args: list[str]):
    for stream in (sys.stdout, sys.stderr):     # paths may contain non-cp1252 letters (ę, ś, ...)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    machine = "--machine" in args
    args = [a for a in args if a != "--machine"]
    if not args:
        print("usage: python -m sonicfire.reports <run folder>")
        return 1

    def progress(f, text):
        print(f"PROGRESS {f:.4f} {text}" if machine else f"[{f * 100:5.1f}%] {text}", flush=True)

    for f in generate_all(args[0], None, progress):
        print(f"FILE {f}" if machine else f"wrote {f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
