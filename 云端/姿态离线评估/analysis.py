"""Causal timing and optional text advice for an archived recording."""

import os
import sys
from collections import deque
from pathlib import Path
from statistics import median

from replay import valid_angles

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.deepseek_advice import choose_advice


MAX_GAP_US = 75_000
WINDOW_US = 1_000_000
CONFIRM_US = 2_000_000
OBSERVE_US = 30_000_000
ADVICE = {
    "check_wear": "先确认设备仍在佩戴，再解释持续的大角度偏移。",
    "check_reference": "重新佩戴后，先记录一段平视作为佩戴参考。",
    "take_break": "确认设备在佩戴且持续低头时，可短暂休息并调整姿势。",
}


def timing(frames, clocks, anchor_lines):
    anchor_start, anchor_end = (line - 2 for line in anchor_lines)
    if not 0 <= anchor_start <= anchor_end < len(frames):
        raise ValueError("Invalid wear reference interval")

    anchor = []
    window = deque()
    reference = run_start = None
    longest_us = 0
    points = []
    for index, (frame, ts) in enumerate(zip(frames, clocks, strict=True)):
        valid = valid_angles(frame)
        if anchor_start <= index <= anchor_end and valid:
            anchor.append(frame["roll_rel_deg"])
        if index == anchor_end and len(anchor) == anchor_end - anchor_start + 1:
            reference = median(anchor)

        if not valid or (index and ts - clocks[index - 1] > MAX_GAP_US):
            window.clear()
            run_start = None

        roll_drop = None
        if index > anchor_end and reference is not None and valid:
            window.append((ts, (reference - frame["roll_rel_deg"] + 180) % 360 - 180))
            while len(window) > 1 and ts - window[1][0] >= WINDOW_US:
                window.popleft()
            if ts - window[0][0] >= WINDOW_US:
                roll_drop = median(drop for _, drop in window)

        candidate = roll_drop is not None and roll_drop >= 15
        if not candidate:
            run_start = None
        elif run_start is None:
            run_start = ts

        run_us = ts - run_start if run_start is not None else 0
        confirmed = candidate and run_us >= CONFIRM_US
        if confirmed:
            longest_us = max(longest_us, run_us)
        points.append({
            "t": round((ts - clocks[0]) / 1_000_000, 6),
            "drop": round(roll_drop, 3) if roll_drop is not None else None,
            "continuous": round(run_us / 1_000_000, 6) if confirmed else None,
            "state": "unknown" if roll_drop is None else (
                "observed" if confirmed else ("candidate" if candidate else "below_threshold")
            ),
            "observation_line_met": bool(confirmed and run_us >= OBSERVE_US),
        })

    return {
        "anchor_roll_deg": reference,
        "longest_conditional_s": round(longest_us / 1_000_000, 6),
        "observation_line_s": OBSERVE_US / 1_000_000,
        "observation_line_met": longest_us >= OBSERVE_US,
        "points": points,
    }


def ai_advice(timed, env=None, open_response=None):
    env = os.environ if env is None else env
    mode = env.get("POSTURE_AI_MODE", "off")
    if mode == "off":
        return {"status": "disabled"}

    rollup = {
        "longest_conditional_s": timed["longest_conditional_s"],
        "observation_line_met": timed["observation_line_met"],
        "wear_state_known": False,
    }
    if mode == "mock":
        return {"status": "mock", "text": ADVICE["check_wear"]}

    if mode != "deepseek":
        return {"status": "configuration_error"}
    return choose_advice(
        rollup, ADVICE, key=env.get("DEEPSEEK_API_KEY", "").strip(),
        model=env.get("DEEPSEEK_MODEL", "deepseek-flash").strip(), open_response=open_response,
    )
