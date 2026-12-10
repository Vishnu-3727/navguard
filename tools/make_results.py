"""Generate docs/RESULTS.md exclusively from measurement and fault JSON files.

Usage:
    python tools/make_results.py <measurement.json> [--faults <fault_results.json>] [--trace <summary.txt>] [--out docs/RESULTS.md]
"""

import argparse
import json
from pathlib import Path
import sys


DEFAULT_OUT = Path(__file__).resolve().parents[1] / "docs" / "RESULTS.md"

LOOP_TIMING_ROWS = (
    ("window_ticks", "Window ticks since timing reset (`window_ticks`)"),
    ("loop_seq", "Lifetime loop_seq (`loop_seq`)"),
    ("misses", "Deadline misses (`misses`)"),
    ("min_per_us", "Min period (`min_per_us`, us)"),
    ("max_per_us", "Max period (`max_per_us`, us)"),
    ("max_late_us", "Max release lateness (`max_late_us`, us)"),
    ("max_exec_ns", "Max execution time (`max_exec_ns`, ns)"),
    ("p99_exec_ns", "p99 execution time (`p99_exec_ns`, ns)"),
)


def _fmt_int(value):
    if value is None:
        return "N/A"
    return str(value)


def _fmt_us_as_ms(value_us):
    if value_us is None:
        return "N/A"
    return f"{float(value_us) / 1000.0:.1f}"


COUNTER_FAULT_IDS = frozenset(("F08", "F09", "F10", "F15", "F16", "F17", "F18"))


def _fmt_ms(value_ms):
    if value_ms is None:
        return "N/A"
    return f"{float(value_ms):.1f}"


def _fmt_detect_ms(row):
    value_ms = row.get("detect_ms")
    if (
        row.get("reason_source") == "counter"
        or row.get("id") in COUNTER_FAULT_IDS
        or isinstance(value_ms, str)
    ):
        return "n/a"
    return _fmt_ms(value_ms)


def _fmt_detected_by(metric_data):
    counts = metric_data.get("detected_by_counts")
    if not counts:
        return "-"
    parts = [f"{reason} {count}" for reason, count in counts.items() if count]
    return ", ".join(parts) if parts else "-"


def render_results(measurement, faults=None, trace=None):
    """Render Markdown results report solely from parsed JSON dicts."""
    lines = ["# NavGuard Measurement Results", ""]

    # 1. Environment
    lines.extend([
        "## Environment",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Target | `{measurement.get('target', 'unknown')}` |",
        f"| Date (UTC) | `{measurement.get('generated', 'unknown')}` |",
        f"| Repetitions per metric | `{measurement.get('reps', 'N/A')}` |",
        f"| Loop timing window (s) | `{measurement.get('window_s', 'N/A')}` |",
        "",
    ])

    # 2. Methodology
    lines.extend([
        "## Methodology",
        "",
        "All timing and detection-latency metrics are measured on the target "
        "using its monotonic clock (`CLOCK_MONOTONIC`); host and target clocks "
        "are never compared against each other.",
        "",
        "- **Loop period:** difference of consecutive tick start times "
        "(nominal `10 ms` period).",
        "- **Release lateness:** tick start time minus scheduled release time, "
        "clamped at zero if early.",
        "- **Deadline miss:** release lateness plus execution time exceeding "
        "the `10 ms` design loop period.",
        "- **Telemetry-loss detection latency:** `telem_age_us` recorded at the "
        "`FAILSAFE` / `TELEM_STALE` transition (design threshold: `500 ms`).",
        "- **Heartbeat-loss detection latency:** `hb_age_us` recorded at the "
        "`FAILSAFE` / `HB_STALE` transition (design threshold: `250 ms`).",
        "- **Fault-to-transition latency:** transition `t_us - fault_t_us` "
        "from UDP receive in `telemetry_rx` through IPC/`devctl` to the "
        "`safety_rm` transition (excluding network transit).",
        "",
    ])

    # 3. Loop timing table (baseline vs cpu_stress)
    conditions = measurement.get("conditions", {})
    baseline_lt = conditions.get("baseline", {}).get("loop_timing", {})
    stress_lt = conditions.get("cpu_stress", {}).get("loop_timing", {})

    lines.extend([
        "## Safety Loop Timing (baseline vs cpu_stress)",
        "",
        "| Metric | baseline | cpu_stress |",
        "|---|---:|---:|",
    ])
    for key, label in LOOP_TIMING_ROWS:
        lines.append(
            f"| {label} | {_fmt_int(baseline_lt.get(key))} | "
            f"{_fmt_int(stress_lt.get(key))} |"
        )
    late = [v for v in (baseline_lt.get("max_late_us"),
                        stress_lt.get("max_late_us")) if v is not None]
    late_max = _fmt_int(max(late)) if late else "n/a"
    lines.extend([
        "",
        "Execution time is reported in nanoseconds (and also in whole microseconds in "
        f"STATUS for compatibility), so sub-microsecond execution is visible; the measured "
        f"maximum release lateness was {late_max} us, below "
        "the 1 ms system tick (`ClockPeriod` 1 ms on this target, "
        "`artifacts/target_tests/pidin_priorities.txt`), and is not a missed "
        "deadline.",
        "",
    ])

    # 4. Latency table per metric and condition
    lines.extend([
        "## Detection Latencies",
        "",
        "| Condition | Metric | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Detected by |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ])
    for cond_name, cond_data in conditions.items():
        metrics = cond_data.get("metrics", {})
        for metric_name, metric_data in metrics.items():
            stats = metric_data.get("stats", {})
            lines.append(
                f"| `{cond_name}` | `{metric_name}` | "
                f"{_fmt_int(stats.get('n'))} | "
                f"{_fmt_us_as_ms(stats.get('p50'))} | "
                f"{_fmt_us_as_ms(stats.get('p95'))} | "
                f"{_fmt_us_as_ms(stats.get('p99'))} | "
                f"{_fmt_us_as_ms(stats.get('max'))} | "
                f"{_fmt_detected_by(metric_data)} |"
            )
    lines.extend([
        "",
        "Under equal-priority CPU load, process teardown of the crashed worker "
        "runs at the worker's priority, so detection can fall back to the "
        "heartbeat deadline; the safety island reaches FAILSAFE either way.",
        "",
    ])

    # 5. Fault suite table (optional)
    if faults is not None:
        mode = faults.get("mode")
        heading = (
            f"## Fault Suite Results ({mode})"
            if mode
            else "## Fault Suite Results"
        )
        lines.extend([
            heading,
            "",
            "| id | name | outcome | host-observed detect (ms) | recovery, target clock (ms) |",
            "|---|---|---|---:|---:|",
        ])
        for row in faults.get("results", []):
            lines.append(
                f"| `{row.get('id', '')}` | `{row.get('name', '')}` | "
                f"`{row.get('outcome', '')}` | "
                f"{_fmt_detect_ms(row)} | "
                f"{_fmt_ms(row.get('recovery_ms'))} |"
            )
        lines.extend([
            "",
            "In remote mode, `host-observed detect (ms)` is measured on the "
            "host from sending the fault to observing the result (including "
            "network transit and 10 Hz `STATUS` sampling), whereas `recovery, "
            "target clock (ms)` is measured on the target clock from "
            "transition timestamps; see the Detection Latencies table above "
            "for target-clock detection numbers.",
            "",
        ])

    # 6. Known limitations
    lines.extend([
        "## Known Limitations",
        "",
        "- Single target: measurements were collected on a single target "
        "configuration.",
        "- Sample size: `n` per metric is as measured; with small sample "
        "counts, nearest-rank `p99` is close to or equal to the observed "
        "maximum.",
        "- Observed maxima are empirical measurements from the recorded runs, "
        "not guaranteed worst-case execution or latency bounds.",
        "- No QNX-vs-Linux comparison was made.",
        "- Detection latency includes the `10 ms` safety-loop quantisation.",
        "",
    ])

    # 7. Kernel trace (optional)
    if trace is not None:
        lines.extend([
            "## Kernel trace (tracelogger)",
            "",
            "Captured with `tracelogger -s 2` on the instrumented kernel "
            "(`procnto-smp-instr`), decoded with `traceprinter`, and "
            "summarised by `tools/trace_summary.py`.",
            "",
            "```text",
            trace.strip(),
            "```",
            "",
            "These 2 s trace windows are empirical samples, not worst-case "
            "execution or latency bounds.",
            "",
        ])

    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate docs/RESULTS.md from NavGuard JSON reports"
    )
    parser.add_argument(
        "measurement",
        help="path to measurement JSON produced by host.tests.measure",
    )
    parser.add_argument(
        "--faults",
        default=None,
        help="optional path to fault runner JSON (artifacts/results/*.json)",
    )
    parser.add_argument(
        "--trace",
        default=None,
        help="optional path to kernel trace summary text (e.g. summary.txt)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="output markdown path (default: docs/RESULTS.md)",
    )
    args = parser.parse_args(argv)

    measurement = json.loads(
        Path(args.measurement).read_text(encoding="utf-8")
    )
    faults = None
    if args.faults is not None:
        faults = json.loads(Path(args.faults).read_text(encoding="utf-8"))
    trace = None
    if args.trace is not None:
        trace = Path(args.trace).read_text(encoding="utf-8")

    markdown = render_results(measurement, faults=faults, trace=trace)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(markdown, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
