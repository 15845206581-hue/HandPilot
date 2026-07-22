from __future__ import annotations

import math
import statistics
import time
from typing import Any, Sequence


Landmark = tuple[float, float, float]
ContactFeature = tuple[float, float, float, float]

WRIST = 0
INDEX_MCP = 5
MIDDLE_MCP = 9
RING_MCP = 13
PINKY_MCP = 17
PALM_CORE_IDS = (WRIST, INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)


def _distance2d(a: Landmark, b: Landmark) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    position = min(
        len(ordered) - 1,
        max(0, round((len(ordered) - 1) * fraction)),
    )
    return ordered[position]


def _robust_sigma(values: Sequence[float], floor: float) -> float:
    if not values:
        return floor
    median = statistics.median(values)
    deviations = [abs(value - median) for value in values]
    mad_sigma = statistics.median(deviations) * 1.4826
    p90_sigma = _percentile(deviations, 0.90) / 1.645
    return max(float(floor), mad_sigma, p90_sigma)


def palm_contact_feature(landmarks: Sequence[Landmark]) -> ContactFeature:
    """Return a fingertip-independent palm feature for desk/lift modelling."""
    if len(landmarks) < 21:
        raise ValueError("21 hand landmarks are required")
    core = [landmarks[index] for index in PALM_CORE_IDS]
    x = sum(point[0] for point in core) / len(core)
    y = sum(point[1] for point in core) / len(core)
    z = sum(point[2] for point in core) / len(core)

    # Apparent palm size is intentionally based only on rigid palm bones.
    # Fingertips would make a click or fist look like a physical hand lift.
    palm_width = _distance2d(landmarks[INDEX_MCP], landmarks[PINKY_MCP])
    palm_depth = _distance2d(landmarks[WRIST], landmarks[MIDDLE_MCP])
    left_depth = _distance2d(landmarks[WRIST], landmarks[INDEX_MCP])
    right_depth = _distance2d(landmarks[WRIST], landmarks[PINKY_MCP])
    scale = max(
        0.0001,
        (palm_width + palm_depth + left_depth + right_depth) / 4.0,
    )
    return x, y, z, math.log(scale)


def _solve_3x3(matrix: list[list[float]], vector: list[float]) -> list[float]:
    augmented = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for column in range(3):
        pivot = max(range(column, 3), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-10:
            raise ValueError("desk calibration points do not span a plane")
        if pivot != column:
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(3):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                value - factor * pivot_value
                for value, pivot_value in zip(augmented[row], augmented[column])
            ]
    return [augmented[index][3] for index in range(3)]


def _least_squares_plane(
    features: Sequence[ContactFeature],
    target_index: int,
) -> list[float]:
    xx = xy = x1 = yy = y1 = 0.0
    xt = yt = total = 0.0
    count = float(len(features))
    for feature in features:
        x, y = feature[0], feature[1]
        target = feature[target_index]
        xx += x * x
        xy += x * y
        x1 += x
        yy += y * y
        y1 += y
        xt += x * target
        yt += y * target
        total += target
    ridge = 1e-7
    matrix = [
        [xx + ridge, xy, x1],
        [xy, yy + ridge, y1],
        [x1, y1, count + ridge],
    ]
    return _solve_3x3(matrix, [xt, yt, total])


def _predict(coefficients: Sequence[float], feature: ContactFeature) -> float:
    return (
        float(coefficients[0]) * feature[0]
        + float(coefficients[1]) * feature[1]
        + float(coefficients[2])
    )


def _fit_plane_robust(
    features: Sequence[ContactFeature],
    target_index: int,
) -> list[float]:
    coefficients = _least_squares_plane(features, target_index)
    residuals = [
        feature[target_index] - _predict(coefficients, feature)
        for feature in features
    ]
    center = statistics.median(residuals)
    sigma = _robust_sigma(residuals, 1e-6)
    filtered = [
        feature
        for feature, residual in zip(features, residuals)
        if abs(residual - center) <= sigma * 3.5
    ]
    if len(filtered) >= max(8, len(features) // 2):
        coefficients = _least_squares_plane(filtered, target_index)
    return [round(value, 9) for value in coefficients]


def _standardized_residual(
    feature: ContactFeature,
    *,
    z_plane: Sequence[float],
    scale_plane: Sequence[float],
    z_sigma: float,
    scale_sigma: float,
) -> tuple[float, float]:
    z_residual = (feature[2] - _predict(z_plane, feature)) / z_sigma
    scale_residual = (feature[3] - _predict(scale_plane, feature)) / scale_sigma
    return z_residual, scale_residual


def fit_desk_reference(
    ground_landmarks: Sequence[Sequence[Landmark]],
) -> dict[str, Any]:
    """Fit the desk surface without assuming which way a hand will lift."""
    ground = [palm_contact_feature(frame) for frame in ground_landmarks]
    if len(ground) < 24:
        return {"version": 1, "valid": False}
    try:
        z_plane = _fit_plane_robust(ground, 2)
        scale_plane = _fit_plane_robust(ground, 3)
    except ValueError:
        return {"version": 1, "valid": False}

    z_raw = [feature[2] - _predict(z_plane, feature) for feature in ground]
    scale_raw = [feature[3] - _predict(scale_plane, feature) for feature in ground]
    z_sigma = _robust_sigma(z_raw, 0.0025)
    scale_sigma = _robust_sigma(scale_raw, 0.010)
    distances = [
        math.hypot(
            *_standardized_residual(
                feature,
                z_plane=z_plane,
                scale_plane=scale_plane,
                z_sigma=z_sigma,
                scale_sigma=scale_sigma,
            )
        )
        for feature in ground
    ]
    ground_p95 = _percentile(distances, 0.95)
    ground_p99 = _percentile(distances, 0.99)
    enter_distance = max(3.2, ground_p99 + 1.25)
    exit_distance = max(
        1.25,
        min(enter_distance * 0.50, ground_p95 + 0.60),
    )
    return {
        "version": 1,
        "valid": True,
        "z_plane": z_plane,
        "scale_plane": scale_plane,
        "z_sigma": round(z_sigma, 7),
        "scale_sigma": round(scale_sigma, 7),
        "enter_distance": round(enter_distance, 3),
        "exit_distance": round(exit_distance, 3),
    }


def desk_residual_distance(
    landmarks: Sequence[Landmark],
    reference: dict[str, Any],
) -> float:
    """Return camera-angle-corrected distance from a calibrated desk surface."""
    if not isinstance(reference, dict) or not bool(reference.get("valid")):
        raise ValueError("a valid desk reference is required")
    feature = palm_contact_feature(landmarks)
    residual = _standardized_residual(
        feature,
        z_plane=reference["z_plane"],
        scale_plane=reference["scale_plane"],
        z_sigma=float(reference["z_sigma"]),
        scale_sigma=float(reference["scale_sigma"]),
    )
    return math.hypot(*residual)


def fit_lift_profile(
    ground_landmarks: Sequence[Sequence[Landmark]],
    lift_landmarks: Sequence[Sequence[Landmark]],
) -> dict[str, Any]:
    """Fit a position-aware desk surface and a calibrated lift direction."""
    ground = [palm_contact_feature(frame) for frame in ground_landmarks]
    lift = [palm_contact_feature(frame) for frame in lift_landmarks]
    if len(ground) < 24 or len(lift) < 16:
        return {"version": 2, "valid": False, "confidence": 0.0}

    desk_reference = fit_desk_reference(ground_landmarks)
    if not bool(desk_reference.get("valid", False)):
        return {"version": 2, "valid": False, "confidence": 0.0}
    z_plane = desk_reference["z_plane"]
    scale_plane = desk_reference["scale_plane"]
    z_sigma = float(desk_reference["z_sigma"])
    scale_sigma = float(desk_reference["scale_sigma"])

    ground_residuals = [
        _standardized_residual(
            feature,
            z_plane=z_plane,
            scale_plane=scale_plane,
            z_sigma=z_sigma,
            scale_sigma=scale_sigma,
        )
        for feature in ground
    ]
    lift_residuals = [
        _standardized_residual(
            feature,
            z_plane=z_plane,
            scale_plane=scale_plane,
            z_sigma=z_sigma,
            scale_sigma=scale_sigma,
        )
        for feature in lift
    ]

    ranked = sorted(lift_residuals, key=lambda item: math.hypot(*item))
    candidate_count = max(8, round(len(ranked) * 0.38))
    candidates = ranked[-candidate_count:]
    direction_z = statistics.median(item[0] for item in candidates)
    direction_scale = statistics.median(item[1] for item in candidates)
    direction_length = math.hypot(direction_z, direction_scale)
    if direction_length < 1.0:
        return {"version": 2, "valid": False, "confidence": 0.0}
    direction = (direction_z / direction_length, direction_scale / direction_length)

    def projection(item: tuple[float, float]) -> float:
        return item[0] * direction[0] + item[1] * direction[1]

    ground_scores = [projection(item) for item in ground_residuals]
    lift_scores = [projection(item) for item in candidates]
    ground_high = max(1.4, _percentile(ground_scores, 0.99))
    ground_abs_p95 = _percentile([abs(value) for value in ground_scores], 0.95)
    lift_low = _percentile(lift_scores, 0.20)
    lift_median = statistics.median(lift_scores)
    separation = lift_low - ground_high

    enter_score = max(2.8, ground_high + 0.9)
    if lift_low > enter_score:
        enter_score = min(10.0, (enter_score + lift_low) / 2.0)
    exit_score = max(1.0, min(enter_score * 0.52, ground_abs_p95 + 0.65))

    x_span = _percentile([item[0] for item in ground], 0.95) - _percentile(
        [item[0] for item in ground], 0.05
    )
    y_span = _percentile([item[1] for item in ground], 0.95) - _percentile(
        [item[1] for item in ground], 0.05
    )
    ground_steps = [
        math.hypot(current[0] - previous[0], current[1] - previous[1])
        for previous, current in zip(ground, ground[1:])
    ]
    ground_step_p95 = _percentile(ground_steps, 0.95)
    coverage = min(1.0, min(x_span / 0.12, y_span / 0.10))
    separation_quality = max(0.0, min(1.0, separation / 5.0))
    lift_strength = max(0.0, min(1.0, (lift_median - 2.0) / 6.0))
    confidence = 0.20 + coverage * 0.25 + separation_quality * 0.30 + lift_strength * 0.25
    valid = bool(
        coverage >= 0.45
        and separation >= 1.1
        and lift_median >= max(3.0, ground_high + 1.4)
    )
    if not valid:
        confidence = min(confidence, 0.59)

    return {
        "version": 2,
        "valid": valid,
        "confidence": round(max(0.0, min(1.0, confidence)), 3),
        "z_plane": z_plane,
        "scale_plane": scale_plane,
        "z_sigma": round(z_sigma, 7),
        "scale_sigma": round(scale_sigma, 7),
        "lift_vector": [round(direction[0], 7), round(direction[1], 7)],
        "enter_score": round(enter_score, 3),
        "exit_score": round(exit_score, 3),
        "ground_score_p95": round(ground_abs_p95, 3),
        "lift_score_median": round(lift_median, 3),
        "ground_x_span": round(x_span, 4),
        "ground_y_span": round(y_span, 4),
        "ground_step_p95": round(ground_step_p95, 6),
    }


def valid_lift_profile(profile: object) -> bool:
    if not isinstance(profile, dict) or not bool(profile.get("valid")):
        return False
    try:
        return (
            int(profile.get("version", 0)) == 2
            and len(profile["z_plane"]) == 3
            and len(profile["scale_plane"]) == 3
            and len(profile["lift_vector"]) == 2
            and float(profile["z_sigma"]) > 0.0
            and float(profile["scale_sigma"]) > 0.0
            and float(profile["enter_score"]) > float(profile["exit_score"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def lift_score(
    landmarks: Sequence[Landmark],
    profile: dict[str, Any],
) -> tuple[float, ContactFeature]:
    if not valid_lift_profile(profile):
        raise ValueError("a valid lift calibration profile is required")
    feature = palm_contact_feature(landmarks)
    residual = _standardized_residual(
        feature,
        z_plane=profile["z_plane"],
        scale_plane=profile["scale_plane"],
        z_sigma=float(profile["z_sigma"]),
        scale_sigma=float(profile["scale_sigma"]),
    )
    direction = profile["lift_vector"]
    score = residual[0] * float(direction[0]) + residual[1] * float(direction[1])
    return score, feature


class LiftRepositionGate:
    """Hysteretic lift/re-place state machine built on a calibrated desk plane."""

    LIFT_CONFIRM_SECONDS = 0.080
    PREFREEZE_TIMEOUT_SECONDS = 0.220
    PREFREEZE_MIN_RISE = 0.20
    FAST_MOTION_COOLDOWN_SECONDS = 0.160
    LAND_CONFIRM_SECONDS = 0.190
    LAND_MAX_MOTION_PX = 18.0

    def __init__(
        self,
        *,
        enabled: bool,
        profile: object,
        screen_width: int,
        screen_height: int,
    ) -> None:
        self.enabled = bool(enabled)
        self.profile: dict[str, Any] = profile.copy() if isinstance(profile, dict) else {}
        self.screen_width = max(1, int(screen_width))
        self.screen_height = max(1, int(screen_height))
        self.state = "grounded"
        self.candidate_started_at: float | None = None
        self.candidate_entered_at: float | None = None
        self.landing_started_at: float | None = None
        self.last_feature: ContactFeature | None = None
        self.last_score: float | None = None
        self.last_updated_at: float | None = None
        self.last_motion_px = 0.0
        self.last_planar_speed = 0.0
        self.last_effective_enter = 0.0
        self.last_fast_planar = False
        self.fast_planar_until = 0.0

    @property
    def ready(self) -> bool:
        return self.enabled and valid_lift_profile(self.profile)

    def configure(self, *, enabled: bool | None = None, profile: object = None) -> None:
        changed = False
        if enabled is not None:
            new_enabled = bool(enabled)
            changed = changed or new_enabled != self.enabled
            self.enabled = new_enabled
        if profile is not None:
            new_profile = profile.copy() if isinstance(profile, dict) else {}
            changed = changed or new_profile != self.profile
            self.profile = new_profile
        if changed:
            self.reset()

    def reset(self) -> None:
        self.state = "grounded"
        self.candidate_started_at = None
        self.candidate_entered_at = None
        self.landing_started_at = None
        self.last_feature = None
        self.last_score = None
        self.last_updated_at = None
        self.last_motion_px = 0.0
        self.last_planar_speed = 0.0
        self.last_effective_enter = 0.0
        self.last_fast_planar = False
        self.fast_planar_until = 0.0

    def update(
        self,
        landmarks: Sequence[Landmark],
        *,
        now: float | None = None,
    ) -> tuple[bool, str, float]:
        if now is None:
            now = time.monotonic()
        if not self.ready:
            self.reset()
            return True, "desk contact disabled", 0.0

        score, feature = lift_score(landmarks, self.profile)
        previous_score = self.last_score
        self.last_score = score
        motion_px = 0.0
        if self.last_feature is not None:
            motion_px = math.hypot(
                (feature[0] - self.last_feature[0]) * self.screen_width,
                (feature[1] - self.last_feature[1]) * self.screen_height,
            )
        elapsed_since_frame = (
            max(0.008, min(0.200, now - self.last_updated_at))
            if self.last_updated_at is not None
            else 0.0
        )
        planar_speed = (
            motion_px / elapsed_since_frame
            if elapsed_since_frame > 0.0
            else 0.0
        )
        self.last_updated_at = now
        self.last_feature = feature
        enter_score = float(self.profile["enter_score"])
        exit_score = float(self.profile["exit_score"])
        screen_diagonal = math.hypot(self.screen_width, self.screen_height)
        learned_step_px = (
            max(0.0, float(self.profile.get("ground_step_p95", 0.0)))
            * screen_diagonal
        )
        fast_step_threshold = max(18.0, learned_step_px * 1.80)
        fast_speed_threshold = max(420.0, screen_diagonal * 0.28)
        raw_fast_planar = bool(
            motion_px >= fast_step_threshold
            or planar_speed >= fast_speed_threshold
        )
        if raw_fast_planar:
            self.fast_planar_until = now + self.FAST_MOTION_COOLDOWN_SECONDS
        fast_planar = raw_fast_planar or now < self.fast_planar_until
        lift_median = float(self.profile.get("lift_score_median", enter_score + 1.5))
        high_speed_enter = max(
            enter_score + 1.0,
            lift_median * 0.68,
        )
        effective_enter = high_speed_enter if fast_planar else enter_score
        self.last_motion_px = motion_px
        self.last_planar_speed = planar_speed
        self.last_effective_enter = effective_enter
        self.last_fast_planar = fast_planar

        if self.state == "grounded":
            self.landing_started_at = None
            ground_high = float(self.profile.get("ground_score_p95", 0.0))
            prefreeze_score = max(
                0.65,
                ground_high + 0.50,
                exit_score * 0.70,
            )
            strong_prefreeze_score = max(
                prefreeze_score + 0.55,
                exit_score + 0.15,
            )
            score_rise = (
                score - previous_score
                if previous_score is not None
                else 0.0
            )

            if self.candidate_started_at is None:
                if fast_planar and score < effective_enter:
                    return True, "desk contact: fast move", score
                should_prefreeze = bool(
                    score >= effective_enter
                    or (
                        not fast_planar
                        and score >= strong_prefreeze_score
                    )
                    or (
                        not fast_planar
                        and score >= prefreeze_score
                        and score_rise >= self.PREFREEZE_MIN_RISE
                    )
                )
                if not should_prefreeze:
                    return True, "desk contact", score
                self.candidate_started_at = now
                self.candidate_entered_at = (
                    now if score >= effective_enter else None
                )
                # Freeze on the first suspicious rising frame.  Confirmation
                # may take a few more frames, but those frames must never be
                # interpreted as cursor movement.
                return False, "lift candidate: cursor paused", score

            if score < prefreeze_score:
                self.candidate_started_at = None
                self.candidate_entered_at = None
                return True, "desk contact", score

            if fast_planar and score < effective_enter:
                self.candidate_started_at = None
                self.candidate_entered_at = None
                return True, "desk contact: fast move", score

            if score >= effective_enter:
                if self.candidate_entered_at is None:
                    self.candidate_entered_at = now
            else:
                # Formal lift confirmation must be continuous.  A single
                # depth/scale spike during a fast desk sweep cannot latch the
                # hand into airborne mode after the score has already fallen.
                self.candidate_entered_at = None
                if (
                    now - self.candidate_started_at
                    >= self.PREFREEZE_TIMEOUT_SECONDS
                ):
                    self.candidate_started_at = None
                    return True, "desk contact", score

            if (
                self.candidate_entered_at is not None
                and now - self.candidate_entered_at >= self.LIFT_CONFIRM_SECONDS
            ):
                self.state = "airborne"
                self.candidate_started_at = None
                self.candidate_entered_at = None
                return False, "hand lifted: reposition", score
            return False, "lift candidate: cursor paused", score

        self.candidate_started_at = None
        self.candidate_entered_at = None
        if score <= exit_score and motion_px <= self.LAND_MAX_MOTION_PX:
            if self.landing_started_at is None:
                self.landing_started_at = now
            if now - self.landing_started_at >= self.LAND_CONFIRM_SECONDS:
                self.state = "grounded"
                self.landing_started_at = None
                self.last_feature = feature
                return False, "hand replaced: cursor reset", score
            return False, "hand placing: hold still", score

        self.landing_started_at = None
        return False, "hand lifted: reposition", score
