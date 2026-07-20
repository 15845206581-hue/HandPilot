from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from unittest.mock import patch

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

from handpilot_engine import HAND_CONNECTIONS
from simulate_virtual_hand import (
    SimulationClock,
    SimulatedMouse,
    make_controller,
    path_length,
)


VIDEO_SOURCES = {
    "resting_hand.mp4": {
        "title": "Close Up Video of a Hand",
        "page": "https://www.pexels.com/video/close-up-video-of-a-hand-7477547/",
        "license": "Pexels free-to-use",
    },
    "touching_tablecloth.mp4": {
        "title": "Hand Touching a Tablecloth",
        "page": "https://www.pexels.com/video/hand-touching-a-tablecloth-8055350/",
        "license": "Pexels free-to-use",
    },
    "topview_tablet.mp4": {
        "title": "Hand Using Digital Tablet on Desk",
        "page": "https://www.pexels.com/video/hand-using-digital-tablet-on-desk-6332945/",
        "license": "Pexels free-to-use",
    },
    "real_mouse_reference.mp4": {
        "title": "Hand On A Computer Mouse",
        "page": "https://www.pexels.com/video/hand-on-a-computer-mouse-853769/",
        "license": "CC0",
    },
    "desk_finger_tapping.mp4": {
        "title": "A Businesswoman Tapping Her Fingers on a Desk",
        "page": "https://www.pexels.com/video/a-businesswoman-tapping-her-fingers-on-a-desk-8439721/",
        "license": "Pexels free-to-use",
    },
    "table_finger_tapping.mp4": {
        "title": "Tapping Fingers On a Table",
        "page": "https://www.pexels.com/video/tapping-fingers-on-a-tavle-5743127/",
        "license": "Pexels free-to-use",
    },
}


REPLAY_PROFILES = {
    "v1.2": {
        "sensitivity": 4.4,
        "smoothing": 0.72,
        "deadzone": 3.0,
        "accel_gain": 0.45,
        "accel_max_multiplier": 1.45,
    },
    "v1.3-real-video": {
        "sensitivity": 3.0,
        "y_gain": 1.0,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    },
    "v1.4-oblique": {
        "sensitivity": 3.0,
        "y_gain": 2.20,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    },
    "v1.5-ergonomic": {
        "sensitivity": 3.0,
        "y_gain": 2.20,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    },
    "v1.6-fist-perspective": {
        "sensitivity": 3.0,
        "y_gain": 2.20,
        "perspective_strength": 2.40,
        "perspective_max_gain": 3.00,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    },
    "v1.7-isolated-finger": {
        "sensitivity": 3.0,
        "y_gain": 2.20,
        "perspective_strength": 2.40,
        "perspective_max_gain": 3.00,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    },
    "v1.8-palm-core": {
        "sensitivity": 3.0,
        "y_gain": 2.20,
        "perspective_strength": 2.40,
        "perspective_max_gain": 3.00,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
        "fist_scroll_sensitivity": 5.0,
    },
    "calm_b": {
        "sensitivity": 3.2,
        "smoothing": 0.76,
        "deadzone": 4.0,
        "accel_gain": 0.30,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.35,
    },
    "calm_c": {
        "sensitivity": 3.4,
        "smoothing": 0.76,
        "deadzone": 3.8,
        "accel_gain": 0.30,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.35,
    },
}


def resize_for_inference(frame, width: int = 640):
    if frame.shape[1] <= width:
        return frame
    scale = width / frame.shape[1]
    return cv2.resize(
        frame,
        (width, max(1, round(frame.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )


def draw_trace(frame, landmarks: list[tuple[float, float, float]]) -> None:
    height, width = frame.shape[:2]
    points = [(round(x * width), round(y * height)) for x, y, _z in landmarks]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, points[a], points[b], (65, 220, 255), 3)
    for point in points:
        cv2.circle(frame, point, 5, (40, 110, 245), -1)


def make_tile(frame, label: str, tile_size: tuple[int, int] = (320, 180)):
    target_w, target_h = tile_size
    scale = min(target_w / frame.shape[1], target_h / frame.shape[0])
    resized = cv2.resize(
        frame,
        (max(1, round(frame.shape[1] * scale)), max(1, round(frame.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )
    tile = cv2.copyMakeBorder(
        resized,
        (target_h - resized.shape[0]) // 2,
        target_h - resized.shape[0] - (target_h - resized.shape[0]) // 2,
        (target_w - resized.shape[1]) // 2,
        target_w - resized.shape[1] - (target_w - resized.shape[1]) // 2,
        cv2.BORDER_CONSTANT,
        value=(7, 13, 23),
    )
    cv2.rectangle(tile, (0, 0), (target_w, 26), (7, 13, 23), -1)
    cv2.putText(
        tile,
        label,
        (8, 18),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (235, 240, 250),
        1,
        cv2.LINE_AA,
    )
    return tile


def save_contact_sheet(tiles: list, path: Path) -> None:
    if not tiles:
        return
    while len(tiles) % 4:
        tiles.append(cv2.UMat(tiles[0].shape[0], tiles[0].shape[1], cv2.CV_8UC3).get())
    rows = [cv2.hconcat(tiles[index : index + 4]) for index in range(0, len(tiles), 4)]
    cv2.imwrite(str(path), cv2.vconcat(rows))


def replay(
    trace: list[list[tuple[float, float, float]] | None],
    fps: float,
    profile: dict[str, float],
) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock(fps)
    controller = make_controller(mouse, **profile)
    statuses: dict[str, int] = {}
    action_events = []
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for frame_index, landmarks in enumerate(trace):
            actions_before = len(mouse.actions)
            if landmarks is None:
                controller.reset()
                status = "no hand"
            else:
                status = controller.update(landmarks)
            statuses[status] = statuses.get(status, 0) + 1
            if len(mouse.actions) > actions_before:
                action_events.append(
                    {
                        "time_s": round(frame_index / fps, 3),
                        "status": status,
                        "actions": [
                            (kind, button)
                            for kind, button, _x, _y in mouse.actions[actions_before:]
                        ],
                    }
                )
            clock.tick()
    return {
        "cursor_path_px": round(path_length(mouse.positions), 2),
        "cursor_net_px": round(math.hypot(mouse.x - 960.0, mouse.y - 540.0), 2),
        "move_events": len(mouse.positions) - 1,
        "actions": [(kind, button) for kind, button, _x, _y in mouse.actions],
        "action_events": action_events,
        "statuses": statuses,
    }


def analyze_video(path: Path, output_dir: Path, model: str) -> dict:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open {path}")
    source_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = max(1, round(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
    # Keep the source cadence (up to 30 FPS) so press velocity and movement
    # filtering are evaluated at the same cadence as the live camera worker.
    stride = max(1, round(source_fps / 30.0))
    target_fps = source_fps / stride
    sample_targets = {
        round(index * (total_frames - 1) / 11)
        for index in range(12)
    }

    options = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=model),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.50,
        min_hand_presence_confidence=0.50,
        min_tracking_confidence=0.50,
    )

    trace: list[list[tuple[float, float, float]] | None] = []
    tiles = []
    detected = 0
    processed = 0
    frame_index = 0
    last_timestamp = 0
    started = time.perf_counter()
    with vision.HandLandmarker.create_from_options(options) as landmarker:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            selected_for_sheet = frame_index in sample_targets
            if frame_index % stride != 0 and not selected_for_sheet:
                frame_index += 1
                continue

            inference_frame = resize_for_inference(frame)
            rgb = cv2.cvtColor(inference_frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            timestamp = max(last_timestamp + 1, round(frame_index / source_fps * 1000))
            last_timestamp = timestamp
            result = landmarker.detect_for_video(image, timestamp)
            landmarks = None
            if result.hand_landmarks:
                landmarks = [
                    (point.x, point.y, point.z)
                    for point in result.hand_landmarks[0]
                ]
                detected += frame_index % stride == 0
                if selected_for_sheet:
                    draw_trace(frame, landmarks)
            if frame_index % stride == 0:
                trace.append(landmarks)
                processed += 1
            if selected_for_sheet:
                state = "hand" if landmarks else "no hand"
                tiles.append(
                    make_tile(
                        frame,
                        f"{frame_index / source_fps:4.1f}s  {state}",
                    )
                )
            frame_index += 1
    cap.release()

    contact_path = output_dir / f"{path.stem}_contact.jpg"
    save_contact_sheet(tiles, contact_path)
    trace_path = output_dir / f"{path.stem}_landmarks.json"
    trace_path.write_text(
        json.dumps(
            {
                "source": VIDEO_SOURCES.get(path.name, {}),
                "source_video": path.name,
                "fps": target_fps,
                "frames": trace,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return {
        **VIDEO_SOURCES.get(path.name, {}),
        "file": path.name,
        "source_fps": round(source_fps, 2),
        "duration_s": round(total_frames / source_fps, 2),
        "processed_fps": round(target_fps, 2),
        "processed_frames": processed,
        "detected_frames": detected,
        "detection_rate": round(detected / max(processed, 1), 3),
        "analysis_s": round(time.perf_counter() - started, 2),
        "contact_sheet": contact_path.name,
        "landmark_trace": trace_path.name,
        "replays": {
            name: replay(trace, target_fps, profile)
            for name, profile in REPLAY_PROFILES.items()
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    reports = [
        analyze_video(path, output_dir, args.model)
        for path in sorted(input_dir.glob("*.mp4"))
    ]
    report_path = output_dir / "report.json"
    report_path.write_text(
        json.dumps({"videos": reports}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
