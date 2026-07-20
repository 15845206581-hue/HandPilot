from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path


PALM_IDS = (0, 5, 9, 13, 17)


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * fraction))
    return ordered[index]


def inspect_trace(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    last = None
    mean_steps = []
    median_steps = []
    residuals = []
    mean_vectors = []
    missing_breaks = 0
    for frame in data["frames"]:
        if frame is None:
            if last is not None:
                missing_breaks += 1
            last = None
            continue
        if last is None:
            last = frame
            continue

        deltas = [
            (
                (frame[index][0] - last[index][0]) * 1920.0,
                (frame[index][1] - last[index][1]) * 1080.0,
            )
            for index in PALM_IDS
        ]
        mean_dx = sum(dx for dx, _dy in deltas) / len(deltas)
        mean_dy = sum(dy for _dx, dy in deltas) / len(deltas)
        median_dx = statistics.median(dx for dx, _dy in deltas)
        median_dy = statistics.median(dy for _dx, dy in deltas)
        mean_steps.append(math.hypot(mean_dx, mean_dy))
        mean_vectors.append((mean_dx, mean_dy))
        median_steps.append(math.hypot(median_dx, median_dy))
        residuals.append(
            statistics.median(
                math.hypot(dx - median_dx, dy - median_dy)
                for dx, dy in deltas
            )
        )
        last = frame

    longest_streak = 0
    streak = 0
    streak_dx = 0.0
    streak_dy = 0.0
    longest_net = 0.0
    last_direction = None
    for dx, dy in mean_vectors:
        magnitude = math.hypot(dx, dy)
        if magnitude < 0.8:
            streak = 0
            streak_dx = 0.0
            streak_dy = 0.0
            last_direction = None
            continue
        direction = (dx / magnitude, dy / magnitude)
        agreement = (
            direction[0] * last_direction[0] + direction[1] * last_direction[1]
            if last_direction is not None
            else 1.0
        )
        if agreement < 0.72:
            streak = 1
            streak_dx = dx
            streak_dy = dy
        else:
            streak += 1
            streak_dx += dx
            streak_dy += dy
        last_direction = direction
        if streak > longest_streak:
            longest_streak = streak
        longest_net = max(longest_net, math.hypot(streak_dx, streak_dy))

    return {
        "file": data["source_video"],
        "pairs": len(mean_steps),
        "missing_breaks": missing_breaks,
        "mean_step_px": round(statistics.mean(mean_steps), 3) if mean_steps else 0.0,
        "median_step_px": round(statistics.mean(median_steps), 3) if median_steps else 0.0,
        "mean_p50": round(percentile(mean_steps, 0.50), 3),
        "mean_p90": round(percentile(mean_steps, 0.90), 3),
        "mean_p99": round(percentile(mean_steps, 0.99), 3),
        "median_p50": round(percentile(median_steps, 0.50), 3),
        "median_p90": round(percentile(median_steps, 0.90), 3),
        "median_p99": round(percentile(median_steps, 0.99), 3),
        "residual_p50": round(percentile(residuals, 0.50), 3),
        "residual_p90": round(percentile(residuals, 0.90), 3),
        "residual_p99": round(percentile(residuals, 0.99), 3),
        "longest_direction_streak": longest_streak,
        "longest_streak_net_px": round(longest_net, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    reports = [
        inspect_trace(path)
        for path in sorted(Path(args.input).glob("*_landmarks.json"))
    ]
    text = json.dumps({"traces": reports}, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
