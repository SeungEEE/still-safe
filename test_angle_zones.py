"""하드웨어/외부 패키지 없는 독립 테스트.

저장소 루트에서: python -m unittest hand.test_angle_zones -v
직접 실행: python hand/test_angle_zones.py -v
두께 통계는 공유 직선에서 경고 띠 외측 두 끝점까지의 수직 거리(px)이다.
"""

import copy
from dataclasses import FrozenInstanceError
import hashlib
import json
import math
from pathlib import Path
import statistics
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .angle_zones import (AngleZones, CalibrationError, DEFAULT_PATH, PANS,
                              TILTS, _default_interpolator, get_zones, polygon_error,
                              zones_error)
else:
    from angle_zones import (AngleZones, CalibrationError, DEFAULT_PATH, PANS,
                             TILTS, _default_interpolator, get_zones, polygon_error,
                             zones_error)


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def area(points):
    return sum(points[i][0] * points[(i + 1) % 4][1]
               - points[i][1] * points[(i + 1) % 4][0] for i in range(4)) / 2


class AngleZonesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_bytes = DEFAULT_PATH.read_bytes()
        cls.data = json.loads(cls.original_bytes)
        cls.raw = {(e["pan"], e["tilt"]): e for e in cls.data}
        cls.zones = AngleZones()

    def assert_geometry(self, result):
        """본체 검증 함수를 호출하지 않는 독립 기하 검사."""
        self.assertTrue(result.valid, result.reason)
        for points in (result.inner, result.middle):
            self.assertEqual(len(points), 4)
            self.assertTrue(all(math.isfinite(v) for p in points for v in p))
            self.assertGreater(area(points), 1e-7)
            for i in range(4):
                self.assertGreater(cross(points[i], points[(i + 1) % 4],
                                         points[(i + 2) % 4]), 1e-7)
            # 볼록성 외에도 비인접 변의 교차/접촉을 직접 확인한다.
            for i, j in ((0, 2), (1, 3)):
                a, b, c, d = points[i], points[i + 1], points[j], points[(j + 1) % 4]
                x, y, z, w = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
                self.assertFalse(x * y <= 0 and z * w <= 0)
        inner, middle = result.inner, result.middle
        self.assertEqual(inner[1], middle[0])
        self.assertEqual(inner[2], middle[3])
        a, b = inner[1:3]
        for i in (0, 3):
            self.assertGreater(cross(a, b, inner[i]), 1e-7)
        for i in (1, 2):
            self.assertLess(cross(a, b, middle[i]), -1e-7)

    def assert_invalid(self, result):
        self.assertFalse(result.valid)
        self.assertIsNone(result.inner)
        self.assertIsNone(result.middle)
        self.assertTrue(result.reason)

    def test_original_grid_metadata_and_exact_coordinates(self):
        self.assertEqual(len(self.data), 9)
        self.assertEqual(len(self.raw), 9)
        self.assertEqual(set(self.raw), {(p, t) for p in PANS for t in TILTS})
        for key, entry in self.raw.items():
            with self.subTest(angles=key):
                self.assertIs(entry["confirmed"]["inner"], True)
                self.assertIs(entry["confirmed"]["middle"], True)
                result = self.zones.interpolate(*key)
                self.assert_geometry(result)
                for name in ("inner", "middle"):
                    self.assertEqual(getattr(result, name), tuple(map(tuple, entry[name])))

    def test_bilinear_nonuniform_cells_and_grid_edges(self):
        for p0, p1 in ((5, 30), (30, 65)):
            for t0, t1 in ((120, 135), (135, 150)):
                for u, v in ((.5, .5), (.2, .7), (0, .4), (1, .6), (.3, 0), (.8, 1)):
                    pan, tilt = p0 + u * (p1 - p0), t0 + v * (t1 - t0)
                    with self.subTest(pan=pan, tilt=tilt):
                        result = self.zones.interpolate(pan, tilt)
                        self.assert_geometry(result)
                        for name in ("inner", "middle"):
                            for i in range(4):
                                for j in range(2):
                                    # 별도의 4가중치 합으로 중첩 선형 보간과 비교한다.
                                    expected = sum(self.raw[p, t][name][i][j] * weight
                                                   for p, t, weight in (
                                                       (p0, t0, (1-u)*(1-v)),
                                                       (p1, t0, u*(1-v)),
                                                       (p0, t1, (1-u)*v), (p1, t1, u*v)))
                                    self.assertAlmostEqual(getattr(result, name)[i][j], expected, places=10)

    def test_unequal_pan_spacing_at_40_degrees(self):
        result = self.zones.interpolate(40, 135)
        expected = (self.raw[30, 135]["inner"][0][0] * 5
                    + self.raw[65, 135]["inner"][0][0] * 2) / 7
        self.assertAlmostEqual(result.inner[0][0], expected, places=10)

    def test_full_half_degree_sweep_and_strip_thickness(self):
        thicknesses, inner_areas, middle_areas = [], [], []
        count = 0
        for pi in range(10, 131):
            for ti in range(240, 301):
                pan, tilt = pi / 2, ti / 2
                with self.subTest(pan=pan, tilt=tilt):
                    result = self.zones.interpolate(pan, tilt)
                    self.assert_geometry(result)
                    a, b = result.inner[1:3]
                    length = math.dist(a, b)
                    thicknesses.extend(abs(cross(a, b, result.middle[i])) / length for i in (1, 2))
                    inner_areas.append(area(result.inner))
                    middle_areas.append(area(result.middle))
                    count += 1
        self.assertEqual(count, 7381)
        self.assertGreater(min(thicknesses), 0)
        print(f"\nHalf-degree sweep: {count} angles, {len(thicknesses)} thickness samples")
        print("Warning strip perpendicular thickness (px): "
              f"min={min(thicknesses):.6f}, max={max(thicknesses):.6f}, "
              f"mean={statistics.fmean(thicknesses):.6f}")
        print(f"Area (px^2): inner={min(inner_areas):.6f}..{max(inner_areas):.6f}, "
              f"middle={min(middle_areas):.6f}..{max(middle_areas):.6f}")

    def test_continuity_across_internal_grid_lines(self):
        for pan, tilt, dp, dt in ((30, 127.5, 1e-8, 0), (47.5, 135, 0, 1e-8),
                                  (30, 135, 1e-8, 1e-8)):
            left = self.zones.interpolate(pan-dp, tilt-dt)
            right = self.zones.interpolate(pan+dp, tilt+dt)
            for name in ("inner", "middle"):
                for a, b in zip(getattr(left, name), getattr(right, name)):
                    self.assertLess(math.dist(a, b), 1e-5)

    def test_no_clipping_and_immutable_results(self):
        result = self.zones.interpolate(5, 120)
        self.assertGreater(result.middle[1][1], 480)
        self.assertLess(result.middle[2][0], 0)
        self.assertGreater(result.inner[0][0], 640)
        with self.assertRaises(TypeError):
            result.inner[0][0] = 0
        with self.assertRaises(FrozenInstanceError):
            result.valid = False

    def test_invalid_angles(self):
        for pan, tilt in ((4.999999, 135), (65.000001, 135), (30, 119.999999),
                          (30, 150.000001), (-100, 200), (None, 135), (30, "135"),
                          (True, 135), (30, False), ([], 135), ({}, 135),
                          (float("nan"), 135), (30, float("inf")),
                          (float("-inf"), 135), (10**400, 135)):
            with self.subTest(pan=pan, tilt=tilt):
                self.assert_invalid(self.zones.interpolate(pan, tilt))

    def test_instance_reads_json_once(self):
        with patch.object(Path, "read_text", autospec=True,
                          return_value=self.original_bytes.decode("utf-8")) as read:
            zones = AngleZones()
            for angles in ((30, 135), (17.5, 127.5), (65, 150)):
                self.assertTrue(zones.interpolate(*angles).valid)
            read.assert_called_once()

    def test_default_api_reads_once(self):
        _default_interpolator.cache_clear()
        try:
            with patch.object(Path, "read_text", autospec=True,
                              return_value=self.original_bytes.decode("utf-8")) as read:
                for _ in range(3):
                    self.assert_geometry(get_zones(47.5, 142.5))
                read.assert_called_once()
        finally:
            _default_interpolator.cache_clear()

    def reject(self, data, pattern):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(CalibrationError, pattern):
                AngleZones(path)

    def test_missing_duplicate_and_unexpected_angles(self):
        self.reject(self.data[:-1], "missing angle")
        self.reject(self.data + [self.data[0]], "duplicate angle")
        data = copy.deepcopy(self.data)
        data[0]["pan"] = 10
        self.reject(data, "unexpected angle")
        for value in (True, "5", None, [], float("nan")):
            data = copy.deepcopy(self.data)
            data[0]["pan"] = value
            self.reject(data, "invalid pan/tilt|non-finite")

    def test_unconfirmed_never_assumed(self):
        for name in ("inner", "middle"):
            for value in (False, 1, "true", None):
                data = copy.deepcopy(self.data)
                data[0]["confirmed"][name] = value
                self.reject(data, name + " unconfirmed")
        data = copy.deepcopy(self.data)
        del data[0]["confirmed"]
        self.reject(data, r"inner unconfirmed[\s\S]*middle unconfirmed")

    def test_metadata_and_shape_errors(self):
        for key, value, message in (
                ("image_width", 320, "640x480"), ("image_height", 240, "640x480"),
                ("coordinate_system", "normalized", "original_image_pixels"),
                ("vertex_order", ["corner_2", "corner_3", "corner_4", "corner_1"], "vertex_order"),
                ("inner", None, "four vertices"), ("middle", [], "four vertices"),
                ("inner", [[0, 0]]*4, "duplicate vertices")):
            data = copy.deepcopy(self.data)
            data[0][key] = value
            self.reject(data, message)
        for value in (True, "20", None, float("inf"), float("nan"), 10**200):
            data = copy.deepcopy(self.data)
            data[0]["inner"][0][0] = value
            data[0]["inner"][0][1] = value
            self.reject(data, "finite|coordinates")
        self.reject({}, "must be a list")
        self.reject([None], "expected object")
        self.reject([], "missing angle")

    def test_geometry_failure_examples(self):
        for points in (
                [[0, 0], [2, 2], [0, 2], [2, 0]],  # 자기 교차
                [[0, 0], [2, 0], [.5, .5], [0, 2]],  # 오목
                [[0, 0], [1, 0], [2, 0], [3, 0]],  # 면적 0
                [[0, 0], [1, 0], [2, 0], [0, 2]],  # 일직선 모서리
                [[0, 0], [1, 0], [0, 0], [0, 2]],  # 중복
                [[0, 0], [3, 0], [1, 0], [0, 2]]):  # 겹치는 변
            with self.subTest(points=points):
                self.assertTrue(polygon_error(points))
                data = copy.deepcopy(self.data)
                data[0]["inner"] = points
                self.reject(data, "inner:")
        data = copy.deepcopy(self.data)
        data[0]["inner"].reverse()
        self.reject(data, "vertex order")

    def test_shared_edge_and_warning_direction_errors(self):
        data = copy.deepcopy(self.data)
        data[0]["middle"][0][0] += .001
        self.reject(data, "shared boundary mismatch")
        inner = ((4, 0), (4, 2), (0, 2), (0, 0))
        outside = ((4, 2), (4, 3), (0, 3), (0, 2))
        inside = ((4, 2), (4, 1), (0, 1), (0, 2))
        self.assertEqual(zones_error(inner, outside), "")
        self.assertTrue(zones_error(inner, inside))
        data = copy.deepcopy(self.data)
        data[0]["inner"] = inner
        data[0]["middle"] = inside
        self.reject(data, "vertex order|outside inner")

    def test_malformed_unreadable_and_duplicate_key_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            with self.assertRaises(CalibrationError):
                AngleZones(path)
            for content in (b"{", b'[{"pan":5,"pan":30}]', b"[NaN]", b"\xff"):
                path.write_bytes(content)
                with self.subTest(content=content), self.assertRaises(CalibrationError):
                    AngleZones(path)

    def test_post_interpolation_geometry_is_rejected(self):
        # 각 보정점은 유효하지만 서로 180도 회전한 대응점은 중간에 붕괴한다.
        data = copy.deepcopy(self.data)
        base_inner = ((4, 0), (4, 2), (0, 2), (0, 0))
        base_middle = ((4, 2), (4, 3), (0, 3), (0, 2))
        for entry in data:
            sign = -1 if entry["pan"] == 30 else 1
            entry["inner"] = [[sign*x, sign*y] for x, y in base_inner]
            entry["middle"] = [[sign*x, sign*y] for x, y in base_middle]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "valid_nodes.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            zones = AngleZones(path)
            self.assert_geometry(zones.interpolate(5, 120))
            result = zones.interpolate(17.5, 127.5)
            self.assert_invalid(result)
            self.assertIn("invalid interpolated geometry", result.reason)

    def test_original_json_unchanged(self):
        self.assertEqual(hashlib.sha256(DEFAULT_PATH.read_bytes()).digest(),
                         hashlib.sha256(self.original_bytes).digest())


if __name__ == "__main__":
    unittest.main()
