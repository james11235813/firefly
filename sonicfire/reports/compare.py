"""Compare designs: aggregate thresholds.csv of many runs, one line per design (Nozzle / config).

    python -m sonicfire.reports.compare "<runs root or run folders>" [-o out_dir]
"""
from __future__ import annotations

import csv
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .thresholds import THRESHOLDS_FILE

PALETTE = ["#e8590c", "#1971c2", "#2f9e44", "#9c36b5", "#f08c00", "#0c8599", "#c2255c", "#5c940d"]


def find_threshold_files(paths) -> list[Path]:
    """thresholds.csv of the given run folders, or anywhere below a given root folder."""
    found = []
    for p in map(Path, paths):
        if p.is_file() and p.name == THRESHOLDS_FILE:
            found.append(p)
        elif (p / THRESHOLDS_FILE).is_file():
            found.append(p / THRESHOLDS_FILE)
        elif p.is_dir():
            found.extend(sorted(p.rglob(THRESHOLDS_FILE)))
    seen, out = set(), []
    for f in found:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def _float(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def read_thresholds(files) -> list[dict]:
    rows = []
    for f in files:
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                freq = _float(r.get("frequency_hz"))
                if freq is None or (r.get("valid") or "").strip().lower() == "no":   # e.g. wax: not compared
                    continue
                rows.append({
                    "design": (r.get("design") or "").strip() or "(no design)",
                    "frequency_hz": freq,
                    "volume_pct": _float(r.get("volume_pct")),
                    "confirmed": (r.get("confirmed") or "").strip().lower() in ("yes", "true", "1"),
                    "peak_pct": _float(r.get("peak_pct")),
                    "trial": r.get("trial", ""),
                    "run": r.get("run") or f.parent.name,
                })
    return rows


@dataclass
class FreqStats:
    frequency_hz: float
    volumes: list = field(default_factory=list)     # confirmed volumes needed
    not_extinguished: int = 0
    peak_pct: float | None = None

    @property
    def n(self) -> int:
        return len(self.volumes)

    @property
    def mean(self):
        return sum(self.volumes) / len(self.volumes) if self.volumes else None

    @property
    def lo(self):
        return min(self.volumes) if self.volumes else None

    @property
    def hi(self):
        return max(self.volumes) if self.volumes else None

    @property
    def std(self):
        if len(self.volumes) < 2:
            return 0.0 if self.volumes else None
        m = self.mean
        return math.sqrt(sum((v - m) ** 2 for v in self.volumes) / (len(self.volumes) - 1))


@dataclass
class DesignStats:
    design: str
    freqs: dict = field(default_factory=dict)       # frequency -> FreqStats
    runs: set = field(default_factory=set)

    def sorted(self) -> list[FreqStats]:
        return [self.freqs[f] for f in sorted(self.freqs)]

    def best(self) -> FreqStats | None:
        ok = [s for s in self.freqs.values() if s.volumes]
        return min(ok, key=lambda s: (s.mean, s.frequency_hz)) if ok else None


def aggregate(rows: list[dict], include_unconfirmed: bool = False) -> dict[str, DesignStats]:
    designs: dict[str, DesignStats] = {}
    for r in rows:
        d = designs.setdefault(r["design"], DesignStats(r["design"]))
        d.runs.add(r["run"])
        fs = d.freqs.setdefault(r["frequency_hz"], FreqStats(r["frequency_hz"]))
        if r["volume_pct"] is not None and (r["confirmed"] or include_unconfirmed):
            fs.volumes.append(r["volume_pct"])
        elif r["volume_pct"] is None:
            fs.not_extinguished += 1
            fs.peak_pct = r["peak_pct"] if fs.peak_pct is None else max(fs.peak_pct, r["peak_pct"] or 0)
    return dict(sorted(designs.items()))


def summary_rows(designs: dict[str, DesignStats]):
    header = ["Design", "Best frequency [Hz]", "Mean volume at best [%]", "Runs", "Frequencies tested",
              "Frequencies extinguished"]
    rows = []
    for d in designs.values():
        b = d.best()
        rows.append([d.design, "" if b is None else f"{b.frequency_hz:g}",
                     "" if b is None else round(b.mean, 1), len(d.runs), len(d.freqs),
                     sum(1 for s in d.freqs.values() if s.volumes)])
    return header, rows


def detail_rows(designs: dict[str, DesignStats]):
    header = ["design", "frequency_hz", "n_extinguished", "mean_volume_pct", "min_volume_pct",
              "max_volume_pct", "std_volume_pct", "n_not_extinguished", "best_for_design"]
    rows = []
    for d in designs.values():
        b = d.best()
        for s in d.sorted():
            rnd = (lambda v: "" if v is None else round(v, 2))
            rows.append([d.design, s.frequency_hz, s.n, rnd(s.mean), rnd(s.lo), rnd(s.hi), rnd(s.std),
                         s.not_extinguished, "yes" if b is s else ""])
    return header, rows


def write_csv(designs: dict[str, DesignStats], path: Path) -> Path:
    header, rows = detail_rows(designs)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return Path(path)


def plot(designs: dict[str, DesignStats], ax):
    """Mean volume needed vs frequency, one line per design; min-max band; best marked ★."""
    for i, d in enumerate(designs.values()):
        color = PALETTE[i % len(PALETTE)]
        stats = [s for s in d.sorted() if s.volumes]
        if stats:
            x = [s.frequency_hz for s in stats]
            ax.plot(x, [s.mean for s in stats], "-o", color=color, lw=1.8, ms=4,
                    label=f"{d.design} ({len(d.runs)} run{'s' if len(d.runs) != 1 else ''})")
            if any(s.n > 1 for s in stats):
                ax.fill_between(x, [s.lo for s in stats], [s.hi for s in stats], color=color, alpha=0.15, lw=0)
        never = [s for s in d.sorted() if not s.volumes and s.not_extinguished]
        if never:
            ax.plot([s.frequency_hz for s in never], [s.peak_pct or 100 for s in never], "^", color=color,
                    mfc="none", ms=7, label=None if stats else f"{d.design} (never extinguished)")
        b = d.best()
        if b is not None:
            ax.plot([b.frequency_hz], [b.mean], "*", color=color, ms=16, mec="#1f2a36", mew=0.8, zorder=5)
            ax.annotate(f"{b.frequency_hz:g} Hz · {b.mean:.0f} %", (b.frequency_hz, b.mean),
                        textcoords="offset points", xytext=(0, -16), ha="center", fontsize=8, color=color,
                        weight="bold")
    ax.set_xlabel("Frequency [Hz]")
    ax.set_ylabel("Volume needed to extinguish [% output]")
    ax.set_ylim(0, 105)
    ax.grid(True, color="#e3e7ec")
    ax.set_title("Volume needed vs frequency (lower is better; ★ = best per design, "
                 "band = min-max of trials, △ = not extinguished)", loc="left", fontsize=9)
    if designs:
        ax.legend(loc="upper right", fontsize=8, frameon=False)


def figure(designs: dict[str, DesignStats], size=(10, 6), dpi=100):
    from matplotlib.figure import Figure     # no pyplot: safe inside the Qt app
    fig = Figure(figsize=size, dpi=dpi)
    ax = fig.add_subplot(111)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    plot(designs, ax)
    fig.tight_layout()
    return fig


def write_png(designs: dict[str, DesignStats], path: Path, dpi: int = 150) -> Path:
    figure(designs).savefig(path, dpi=dpi)
    return Path(path)


def main(args: list[str]) -> int:
    out = Path(".")
    if "-o" in args:
        i = args.index("-o")
        out = Path(args[i + 1])
        args = args[:i] + args[i + 2:]
    files = find_threshold_files(args or ["."])
    designs = aggregate(read_thresholds(files))
    if not designs:
        print("No thresholds.csv found")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    print("wrote", write_png(designs, out / "design_comparison.png"))
    print("wrote", write_csv(designs, out / "design_comparison.csv"))
    header, rows = summary_rows(designs)
    for r in [header] + rows:
        print("  ".join(str(x) for x in r))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
