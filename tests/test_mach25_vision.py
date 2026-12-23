"""25马赫视觉工具单测（0.3.9 M7/M11：实测车道换算 + 车锚像素阈值按 1080p 基准缩放；M15/M16：锥色相/粘连宽容、道具过滤）。"""

from __future__ import annotations

import unittest
from unittest import mock

import numpy as np

from arcade_ace.data import palette
from arcade_ace.games.mach25_brain import Hazard, TrackItem, rung_distance
from arcade_ace.vision.mach25_vision import (
    Mach25RawFrame,
    Mach25Vision,
    car_anchor_px_bounds,
    detect_rung_peaks,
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


class TestMach25AnchorTilt(unittest.TestCase):

    def test_low_pixel_tilt_flame_tracks_near_last_anchor(self) -> None:
        # 0.3.9 M28：变道倾斜时蓝焰只剩 ~14px 竖条；距上次车锚 0.02 内应继续采信，而不是判 anchor_ok=False
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        x0 = int(round(0.482 * 1920)); y0 = int(0.88 * 1080)
        rgb[y0:y0 + 16, x0:x0 + 1] = (0, 0, 255)   # 16 px 细竖条（实际倾斜帧 14~20px）
        v = Mach25Vision()
        v._car_x = 0.495
        self.assertTrue(v._update_car_anchor(rgb))
        self.assertAlmostEqual(v._car_x, 0.482, delta=0.02)

    def test_low_pixel_far_blue_clock_rejected(self) -> None:
        # 低像素兜底必须卡「距上次车锚 ≤0.09」：远处蓝色怀表/装饰 14px 不能把车锚拽走
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        x0 = int(round(0.300 * 1920)); y0 = int(0.88 * 1080)
        rgb[y0:y0 + 16, x0:x0 + 1] = (0, 0, 255)
        v = Mach25Vision()
        v._car_x = 0.500
        self.assertFalse(v._update_car_anchor(rgb))
        self.assertAlmostEqual(v._car_x, 0.500, places=6)


class TestMach25M37HazardCarry(unittest.TestCase):

    def test_single_frame_dropout_is_carried(self) -> None:
        import time as _time
        from arcade_ace.games.mach25_brain import Hazard
        v = Mach25Vision()
        v._hazard_carry = [(Hazard(lane=1.0, y=0.60), _time.monotonic())]
        out = v._carry_missed_hazards([])
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].lane, 1.0)
        # 连续第二帧仍丢检：续期不超过 carry_s，仍应保持
        out2 = v._carry_missed_hazards([])
        self.assertEqual(len(out2), 1)

    def test_matched_or_stale_or_near_car_is_not_carried(self) -> None:
        import time as _time
        from arcade_ace.games.mach25_brain import Hazard
        v = Mach25Vision()
        v._hazard_carry = [(Hazard(lane=1.0, y=0.60), _time.monotonic())]
        self.assertEqual(v._carry_missed_hazards([Hazard(lane=1.05, y=0.62)]),
                         [Hazard(lane=1.05, y=0.62)])
        v._hazard_carry = [(Hazard(lane=1.0, y=0.60), _time.monotonic() - 0.5)]
        self.assertEqual(v._carry_missed_hazards([]), [])
        v._hazard_carry = [(Hazard(lane=1.0, y=0.89), _time.monotonic())]
        self.assertEqual(v._carry_missed_hazards([]), [])


class TestMach25SteerConstants(unittest.TestCase):

    def test_hold_constants(self) -> None:
        # 0.3.11 M39：350~470KM/H 实测旧 0.14s 压不出位移 → 上限 0.70、容差 0.22、冷却 0.20、重按 0.06
        self.assertAlmostEqual(palette.MACH25_STEER_HOLD_S, 0.10)
        self.assertAlmostEqual(palette.MACH25_STEER_HOLD_MAX_S, 0.70)
        self.assertAlmostEqual(palette.MACH25_STEER_ARRIVE_TOL, 0.22)
        # 0.3.19 M52：21:09 局松手滑行 τ≈0.34（249KM/H），旧 0.28 偏小
        self.assertAlmostEqual(palette.MACH25_STEER_COAST_TAU_S, 0.34)
        self.assertAlmostEqual(palette.MACH25_STEER_COOLDOWN_S, 0.20)
        self.assertAlmostEqual(palette.MACH25_STEER_REVERSE_LOCK_S, 0.22)
        self.assertLess(palette.MACH25_STEER_HOLD_S, palette.MACH25_STEER_HOLD_MAX_S)
        # 0.3.11 M39：贴边余量 0.45→0.20，lane=-1.62 仍允许左打到 -2 道中心
        self.assertAlmostEqual(palette.MACH25_STEER_EDGE_MARGIN, 0.20)

    def test_m17_cone_color_and_fill_constants(self) -> None:
        self.assertAlmostEqual(palette.MACH25_CONE_MIN_FILL, 0.35)
        # 0.3.9 M31：删除低 Hue 第一段，只保留高饱和紫红段（H≥148 S≥135 V≥95）
        self.assertEqual(len(palette.MACH25_CONE_HSV), 1)
        self.assertEqual(palette.MACH25_CONE_HSV[0][0], (148, 135, 95))
        self.assertEqual(palette.MACH25_CONE_HSV[0][1], (179, 255, 255))


W, H = 1920, 1080
Y_TOP = int(H * palette.MACH25_SCAN_Y_TOP)
Y_BOTTOM = int(H * palette.MACH25_SCAN_Y_BOTTOM)


def _hsv() -> np.ndarray:
    return np.zeros((H, W, 3), dtype=np.uint8)


class TestMach25ConeTuning(unittest.TestCase):
    """M15：12-21 18:50 局金色隧道远距双锥 H≈169、粘连 37×15（aspect 0.41）都被旧阈值滤掉 → 全程“没锥”。"""

    def test_golden_tunnel_merged_pair_detected(self) -> None:
        hsv = _hsv()
        hsv[500:515, 900:935] = (169, 200, 150)   # 两只锥被 close(5) 粘成一个 35×15 blob，H=169
        v = Mach25Vision()
        out = v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 1)
        self.assertTrue(-1.0 < out[0].lane < -0.5)

    def test_normal_cone_still_detected(self) -> None:
        hsv = _hsv()
        hsv[400:430, 1000:1014] = (158, 200, 160)   # 常规紫锥（旧色相内）
        v = Mach25Vision()
        out = v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 1)
        # 0.3.18 M50：视觉必须把锥斑块归一化高/宽带出来（供尺寸→距离/TTC）
        self.assertAlmostEqual(out[0].h, 30.0 / H, places=3)
        self.assertAlmostEqual(out[0].w, 14.0 / W, places=3)

    def test_m26_cone_lane_uses_absolute_center_not_car_anchor(self) -> None:
        # 0.3.9 M26：21:14 局车在 -2.00 时同车道真锥被旧相对公式判成 -1.45（差 0.55 道）→ 闪避反向。
        # 目标画在绝对车道 -2 的中心（y≈0.49 → pitch≈0.0293，x≈0.4413），无论车锚在哪、传入 lane 是多少，
        # 检出的绝对车道都应是 -2 附近。
        hsv = _hsv()
        y_px = 530
        p = lane_pitch(y_px / H)
        cx = int(round((0.5 - 2.0 * p) * W))
        hsv[500:y_px, cx - 7:cx + 7] = (158, 210, 160)
        v = Mach25Vision()
        v._car_x = 0.311   # 车在 -2 道的车锚
        out = v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60, lane=-2.0)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].lane, -2.0, delta=0.12)

    def test_flat_stripe_still_filtered(self) -> None:
        hsv = _hsv()
        hsv[500:515, 900:990] = (169, 200, 150)     # aspect 15/90=0.17 过扁 → 不是锥
        v = Mach25Vision()
        self.assertEqual(v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60), [])

    def test_m17_low_s_purple_edge_filtered(self) -> None:
        # 19:26 局附图假锥（蓝色怀表左下边缘）：H≈165 S≈130–157 → 第二段 S 下限 150 后不再命中
        hsv = _hsv()
        hsv[500:540, 1000:1020] = (165, 130, 140)
        v = Mach25Vision()
        self.assertEqual(v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60), [])

    def test_m17_low_fill_fragment_filtered(self) -> None:
        # 斜线/边框碎片：外接框 20×40、面积仅 40px（fill 0.05 < 0.35）→ 不是锥；同外框实心锥保留
        hsv = _hsv()
        for i in range(40):
            hsv[500 + i, 1000 + (i % 20)] = (158, 210, 150)
        v = Mach25Vision()
        self.assertEqual(v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 20), [])
        hsv2 = _hsv()
        hsv2[500:540, 1000:1020] = (158, 210, 150)
        out = v._detect_hazards(hsv2, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 1)


    def test_m32_adjacent_cones_not_merged_into_middle_fake_lane(self) -> None:
        # 0.3.9 M32：19.80s 并排两道真锥（+0.13 与 +1.05，同 y≈0.68）被旧 0.75 容差合并成中间假车道 +0.43，
        # 保命闪避看不到本车道锥 → 正撞。新容差 0.32 必须保留为两只独立锥。
        hsv = _hsv()
        y_px = int(0.68 * H)
        p = lane_pitch(y_px / H)
        for lane in (-0.13, -1.05):
            cx = int(round((0.5 - lane * p) * W))
            hsv[y_px - 35:y_px + 5, cx - 8:cx + 8] = (158, 210, 160)
        v = Mach25Vision()
        out = v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 2)
        lanes = sorted(round(h.lane, 2) for h in out)
        self.assertAlmostEqual(lanes[0], 0.13, delta=0.08)
        self.assertAlmostEqual(lanes[1], 1.05, delta=0.08)
        self.assertGreater(palette.MACH25_SAFETY_LANE_HALF, 0.60)   # M32 0.65：车在 1.16 仍能看见 1.05 锥


class TestMach25ItemFilter(unittest.TestCase):
    """M16：道具与尖锥共用近场/车体过滤；静止假道具走独立命名空间，和锥互不干扰。"""

    def test_items_near_car_and_in_car_zone_dropped(self) -> None:
        hsv = _hsv()
        hsv[520:560, 940:970] = (30, 150, 180)    # 远处绿 boost（y≈0.52，路中）→ 保留
        hsv[900:940, 940:970] = (30, 150, 180)    # 近场（y≈0.87 ≥ NEAR_Y_MAX）→ 丢
        hsv[820:850, 950:980] = (30, 150, 180)    # 车体遮挡区（y≈0.787 ≥ 0.78 且贴着车锚）→ 丢
        hsv[690:730, 940:990] = (25, 170, 210)    # 橙色引擎盖（y≈0.676 ≥ 0.62 且贴着车锚）→ 丢
        hsv[600:616, 1000:1012] = (30, 150, 180)  # 12×16 小碎片（< 4×min_area）→ 丢
        v = Mach25Vision()
        items = v._detect_items(hsv, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].kind, 'boost')
        self.assertAlmostEqual(items[0].y, 560.0 / H, places=3)

    def test_green_road_hue_not_boost(self) -> None:
        # 12-21 18:50 绿隧道路面色阶 H≈42–45：收窄 BOOST_HSV 上界后不再命中
        hsv = _hsv()
        hsv[500:545, 800:1110] = (44, 220, 190)
        v = Mach25Vision()
        self.assertEqual(v._detect_items(hsv, H, W, Y_TOP, Y_BOTTOM, 60), [])

    def test_item_static_filter_isolated_from_hazards(self) -> None:
        v = Mach25Vision()
        key = (0.5, 0.5)
        hz = Hazard(lane=0.0, y=0.5, kind='cone')
        item_key = ('boost', 0.5, 0.5)
        it = TrackItem(kind='boost', lane=0.0, y=0.5)
        with mock.patch('arcade_ace.vision.mach25_vision.time.monotonic') as clock:
            # 锥：只出现 1 次（不触发静止拦截）
            clock.return_value = 100.0
            self.assertEqual(len(v._drop_static([(key, hz)])), 1)
            # 道具：同一屏幕位置持续 1.5s 出现 4 次 → 判为静止假道具
            for t in (101.5, 102.0, 102.5, 103.0):
                clock.return_value = t
                kept = v._drop_static([(item_key, it)], v._item_static_seen, v._item_static_blocked)
                if t < 103.0:
                    self.assertEqual(len(kept), 1)
                else:
                    self.assertEqual(kept, [])
            # 同一时刻锥的 key 不受道具拦截影响；移动中的道具（key 变了）也不被拦
            clock.return_value = 103.0
            self.assertEqual(len(v._drop_static([(key, hz)])), 1)
            moving_key = ('boost', 0.54, 0.50)
            kept2 = v._drop_static([(moving_key, it)], v._item_static_seen, v._item_static_blocked)
            self.assertEqual(len(kept2), 1)


class TestMach25M31ConeFilters(unittest.TestCase):
    """0.3.9 M31：22:48 局复盘 —— 假近锥（车尾紫焰/蓝灰钟边）与真锥被 CAR_ZONE 半宽 0.60 误吞。"""

    def test_old_low_hue_segment_blue_clock_edge_rejected(self) -> None:
        # 旧第一段 (118–136) 会收进蓝紫怀表/车尾焰；新单段 H≥148 → 140 色相不再算锥
        hsv = _hsv()
        hsv[480:520, 1000:1020] = (132, 200, 150)
        v = Mach25Vision()
        self.assertEqual(v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60), [])

    def test_small_near_car_tail_flame_rejected(self) -> None:
        # 202.5 帧实测：车尾紫焰 x≈0.402 y≈0.733 面积≈230（1080p 尺度 ~180–260）→ 近场面积门槛丢弃
        hsv = _hsv()
        hsv[785:815, 767:777] = (163, 190, 155)   # x≈0.402, bottom≈0.755, area≈300, aspect 3.0
        v = Mach25Vision()
        v._car_x = 0.402
        self.assertEqual(v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60), [])

    def test_large_near_true_cone_not_eaten_by_car_zone(self) -> None:
        # 203.75 帧实测大真锥（x≈0.430 y≈0.739 area 6021@1440p）：贴车轴 + y≥0.80 也因面积大而保留
        hsv2 = _hsv()
        hsv2[800:886, 930:970] = (163, 188, 154)  # bottom≈0.820, area 3440, x≈0.495, aspect 2.15
        v = Mach25Vision()
        v._car_x = 0.495
        out = v._detect_hazards(hsv2, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 1)
        self.assertTrue(0.74 < out[0].y < 0.84)

    def test_far_small_true_cone_still_detected(self) -> None:
        # 203.75 帧远中真锥 y≈0.486 area≈411@1440p → 1080p 约 230：y<0.60 不触发近场面积门槛
        hsv = _hsv()
        hsv[500:520, 940:955] = (163, 184, 152)   # bottom≈0.481, area 300, aspect 1.33
        v = Mach25Vision()
        out = v._detect_hazards(hsv, H, W, Y_TOP, Y_BOTTOM, 60)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].y, 520.0 / H, places=3)

    def test_car_zone_constant_is_halfwidth_and_ymin(self) -> None:
        half, ymin = palette.MACH25_CAR_ZONE
        self.assertAlmostEqual(half, 0.085)
        self.assertAlmostEqual(ymin, 0.80)
        self.assertEqual(len(palette.MACH25_CAR_ZONE), 2)


class TestMach25M33CarY(unittest.TestCase):

    def test_car_row_constant_matches_measured_flame_y(self) -> None:
        self.assertAlmostEqual(palette.MACH25_CAR_ROW_Y, 0.722, places=3)
        self.assertAlmostEqual(lane_from_car_x(0.368, 0.722), -2.06, places=2)

    def test_raw_frame_car_y_default(self) -> None:
        self.assertAlmostEqual(Mach25RawFrame().car_y, palette.MACH25_CAR_ROW_Y, places=6)

    def test_update_anchor_records_measured_y(self) -> None:
        v = Mach25Vision()
        rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
        rgb[760:800, 940:980] = (0, 0, 255)   # 蓝焰 40x40，质心 (0.5, 0.72)
        self.assertTrue(v._update_car_anchor(rgb))
        self.assertAlmostEqual(v.car_x, 0.5, places=3)
        self.assertAlmostEqual(v.car_y, (780.0) / 1080.0, places=3)
        self.assertAlmostEqual(v.car_y, 0.722, places=3)



class TestMach25M38ItemHazardFilter(unittest.TestCase):

    def test_hazard_on_boost_icon_rejected_but_real_cone_kept(self) -> None:
        hazards = [Hazard(lane=-0.22, y=0.50), Hazard(lane=1.10, y=0.48)]
        items = [TrackItem(kind='boost', lane=-0.25, y=0.50)]
        out = Mach25Vision._reject_hazards_on_items(hazards, items)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0].lane, 1.10)

    def test_no_items_keeps_all_hazards(self) -> None:
        hazards = [Hazard(lane=0.0, y=0.45)]
        self.assertEqual(Mach25Vision._reject_hazards_on_items(hazards, []), hazards)


class TestMach25M66RungVision(unittest.TestCase):

    def test_detect_rung_peaks_on_synthetic_perspective_lines(self) -> None:
        h, w = 360, 640
        rgb = np.full((h, w, 3), 150, dtype=np.uint8)
        ys = [0.52, 0.55, 0.585, 0.625, 0.675, 0.74, 0.825]
        for y in ys:
            yy = int(y * h)
            rgb[yy:yy + 2, :] = (55, 55, 55)
        peaks, conf = detect_rung_peaks(rgb)
        self.assertGreaterEqual(len(peaks), 4)
        self.assertGreater(conf, 0.45)
        self.assertEqual(peaks, sorted(peaks))
        # 合成线间隔递增，检测峰值应接近真实横格 y（允许 1 像素误差）
        for pk in peaks:
            self.assertLess(min(abs(pk - y) for y in ys), 0.01)
        d_far = rung_distance(peaks, 0.56, 0.84)
        d_near = rung_distance(peaks, 0.70, 0.84)
        self.assertGreater(d_far, d_near)
        self.assertGreater(d_near, 0.0)

    def test_detect_rung_peaks_flat_image_returns_empty(self) -> None:
        rgb = np.full((360, 640, 3), 120, dtype=np.uint8)
        peaks, conf = detect_rung_peaks(rgb)
        self.assertEqual(peaks, [])
        self.assertEqual(conf, 0.0)

    def test_raw_frame_rung_fields_default(self) -> None:
        fr = Mach25RawFrame()
        self.assertFalse(fr.rung_ok)
        self.assertEqual(fr.rung_peaks, [])
        self.assertEqual(fr.rung_conf, 0.0)


if __name__ == '__main__':
    unittest.main()