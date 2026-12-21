"""25马赫视觉工具单测（0.3.9 M7/M11：实测车道换算 + 车锚像素阈值按 1080p 基准缩放）。"""

from __future__ import annotations

import unittest

from arcade_ace.data import palette
from arcade_ace.vision.mach25_vision import (
    Mach25RawFrame,
    car_anchor_px_bounds,
    lane_from_car_x,
    lane_offset_to_x_ratio,
    lane_pitch,
)


class TestMach25LaneFromCarX(unittest.TestCase):

    def test_center_car_x_is_lane_zero(self) -> None:
        self.assertAlmostEqual(lane_from_car_x(palette.MACH25_LANE_CENTER_X), 0.0, places=6)

    def test_inverse_of_offset_to_x(self) -> None:
        # 车在中央车道：lane_offset_to_x_ratio(k) 的 x 代回 lane_from_car_x 应得回整数车道 k
        for k in (-2.0, -1.0, 0.0, 1.0, 2.0):
            for y in (0.55, 0.70, 0.86, 0.92):
                x = lane_offset_to_x_ratio(k, y, palette.MACH25_LANE_CENTER_X)
                self.assertAlmostEqual(lane_from_car_x(x, y), k, places=6)

    def test_one_lane_pixel_width_at_car_row(self) -> None:
        # 在参考行 y=0.92 上，向右 1 条车道 = 车锚 +pitch(0.92)
        p = lane_pitch(palette.MACH25_CAR_ROW_Y)
        self.assertGreater(p, 0.05)
        self.assertAlmostEqual(lane_from_car_x(0.5 + p), 1.0, places=6)
        self.assertAlmostEqual(lane_from_car_x(0.5 - p), -1.0, places=6)

    def test_raw_frame_anchor_ok_defaults_false(self) -> None:
        # 默认 anchor_ok=False：没测到蓝焰的帧不得拿去更新「实测车道」
        self.assertFalse(Mach25RawFrame().anchor_ok)


class TestCarAnchorPxBounds(unittest.TestCase):

    def test_1080p_reference_is_unscaled(self) -> None:
        self.assertEqual(car_anchor_px_bounds(1920, 1080),
                         (palette.MACH25_CAR_ANCHOR_MIN_PX, palette.MACH25_CAR_ANCHOR_MAX_PX))

    def test_1440p_scaled_by_area(self) -> None:
        lo, hi = car_anchor_px_bounds(2560, 1440)
        scale = (2560 * 1440) / (1920.0 * 1080.0)
        self.assertEqual(lo, round(palette.MACH25_CAR_ANCHOR_MIN_PX * scale))
        self.assertEqual(hi, round(palette.MACH25_CAR_ANCHOR_MAX_PX * scale))

    def test_720p_scaled_down(self) -> None:
        lo, hi = car_anchor_px_bounds(1280, 720)
        self.assertEqual(lo, 13)
        self.assertEqual(hi, 1778)

    def test_minimum_one_pixel(self) -> None:
        lo, hi = car_anchor_px_bounds(64, 36)
        self.assertGreaterEqual(lo, 1)
        self.assertGreater(hi, lo)


class TestMach25SteerConstants(unittest.TestCase):

    def test_hold_constants(self) -> None:
        # 0.3.9 M7/M10/M12（2026-12-21）：按满 0.20s 即松手、兜底 0.24s、到位容差 0.35 道、松手冷却 0.45s
        self.assertAlmostEqual(palette.MACH25_STEER_HOLD_S, 0.20)
        self.assertAlmostEqual(palette.MACH25_STEER_HOLD_MAX_S, 0.24)
        self.assertAlmostEqual(palette.MACH25_STEER_ARRIVE_TOL, 0.35)
        self.assertAlmostEqual(palette.MACH25_STEER_COOLDOWN_S, 0.45)
        self.assertLess(palette.MACH25_STEER_HOLD_S, palette.MACH25_STEER_HOLD_MAX_S)


if __name__ == '__main__':
    unittest.main()