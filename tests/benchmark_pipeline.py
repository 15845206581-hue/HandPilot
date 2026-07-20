from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

from camera_worker import LatestFrameReader


def open_camera(index: int):
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(index)
    return cap


def resize_for_inference(frame, width: int):
    if width <= 0 or frame.shape[1] <= width:
        return frame
    scale = width / frame.shape[1]
    height = max(1, round(frame.shape[0] * scale))
    return cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)


def options(model: str):
    return vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=model),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.68,
        min_hand_presence_confidence=0.68,
        min_tracking_confidence=0.68,
    )


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * fraction))
    return ordered[index]


def run(camera: int, model: str, output: str | None) -> dict:
    cap = open_camera(camera)
    if not cap.isOpened():
        raise RuntimeError(f"camera {camera} is unavailable")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 540)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    for _ in range(8):
        cap.read()

    frames = []
    capture_times = []
    for _ in range(45):
        started = time.perf_counter()
        ok, frame = cap.read()
        capture_times.append(time.perf_counter() - started)
        if ok:
            frames.append(cv2.flip(frame, 1))
    cap.release()
    if not frames:
        raise RuntimeError("camera opened but produced no frames")

    results = []
    for width in (0, 480, 384):
        latencies = []
        hands_seen = 0
        with vision.HandLandmarker.create_from_options(options(model)) as landmarker:
            for frame_id, frame in enumerate(frames, start=1):
                started = time.perf_counter()
                infer_frame = resize_for_inference(frame, width)
                rgb = cv2.cvtColor(infer_frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                result = landmarker.detect_for_video(image, frame_id * 33)
                latencies.append(time.perf_counter() - started)
                hands_seen += bool(result.hand_landmarks)
        results.append(
            {
                "inference_width": width or frames[0].shape[1],
                "inference_height": (
                    frames[0].shape[0]
                    if width <= 0
                    else round(frames[0].shape[0] * min(1.0, width / frames[0].shape[1]))
                ),
                "fps_without_capture": round(len(latencies) / sum(latencies), 2),
                "mean_ms": round(statistics.mean(latencies) * 1000, 2),
                "p95_ms": round(percentile(latencies, 0.95) * 1000, 2),
                "frames_with_hand": hands_seen,
            }
        )

    capture_mean = statistics.mean(capture_times)
    live_cap = open_camera(camera)
    live_cap.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
    live_cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 540)
    live_cap.set(cv2.CAP_PROP_FPS, 30)
    live_cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    reader = LatestFrameReader(live_cap)
    reader.start()
    live_latencies = []
    live_hands = 0
    last_timestamp_ms = 0
    try:
        with vision.HandLandmarker.create_from_options(options(model)) as landmarker:
            started = time.perf_counter()
            for _ in range(90):
                frame = reader.read(timeout=1.0)
                if frame is None:
                    continue
                frame = cv2.flip(frame, 1)
                inference_frame = resize_for_inference(frame, 640)
                rgb = cv2.cvtColor(inference_frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                timestamp_ms = max(last_timestamp_ms + 1, time.monotonic_ns() // 1_000_000)
                last_timestamp_ms = timestamp_ms
                inference_started = time.perf_counter()
                result = landmarker.detect_for_video(image, timestamp_ms)
                live_latencies.append(time.perf_counter() - inference_started)
                live_hands += bool(result.hand_landmarks)
            elapsed = time.perf_counter() - started
    finally:
        reader.stop()
        live_cap.release()

    report = {
        "camera": camera,
        "camera_frame": [frames[0].shape[1], frames[0].shape[0]],
        "captured_frames": len(frames),
        "capture_mean_ms": round(capture_mean * 1000, 2),
        "capture_fps": round(1.0 / capture_mean, 2),
        "inference": results,
        "overlapped_pipeline": {
            "inference_width": 640,
            "processed_frames": len(live_latencies),
            "actual_fps": round(len(live_latencies) / elapsed, 2),
            "mean_inference_ms": round(statistics.mean(live_latencies) * 1000, 2),
            "frames_with_hand": live_hands,
        },
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if output:
        Path(output).write_text(text, encoding="utf-8")
    print(text)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    run(args.camera, args.model, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
