from __future__ import annotations

import argparse
import json
from pathlib import Path

from analyze_real_videos import REPLAY_PROFILES, VIDEO_SOURCES, replay


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    reports = []
    for path in sorted(Path(args.input).glob("*_landmarks.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        reports.append(
            {
                **VIDEO_SOURCES.get(data["source_video"], {}),
                "file": data["source_video"],
                "processed_fps": data["fps"],
                "replays": {
                    name: replay(data["frames"], float(data["fps"]), profile)
                    for name, profile in REPLAY_PROFILES.items()
                },
            }
        )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"videos": reports}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
