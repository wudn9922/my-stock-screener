"""Golden byte tests for producer-specific JSON formats. No report files or external I/O."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import jsonio


class JsonIoTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "output.json"

    def test_read_fallback_preserves_null_false_and_non_object_values(self):
        fallback = object()
        self.assertIs(jsonio.read_json(self.path, fallback), fallback)
        with self.assertRaises(FileNotFoundError):
            jsonio.read_json(self.path)
        for content, error in [(b'[', json.JSONDecodeError), (b'\xff', UnicodeDecodeError)]:
            self.path.write_bytes(content)
            self.assertIs(jsonio.read_json(self.path, fallback), fallback)
            with self.assertRaises(error):
                jsonio.read_json(self.path)
        for value in (None, False, 0, [], "台北"):
            self.path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(jsonio.read_json(self.path, fallback), value)

    def test_inflight_file_is_not_picked_up_by_report_globs(self):
        self.path.write_text("null", encoding="utf-8")
        replace = os.replace

        def observe_then_publish(source, target):
            self.assertEqual(source.parent, target.parent)
            self.assertRegex(source.name, r"^output\.json\.tmp-[0-9a-f]{32}$")
            self.assertEqual(list(self.folder.glob("*.json")), [self.path])
            self.assertIsNone(jsonio.read_json(self.path))
            return replace(source, target)

        with patch.object(jsonio.os, "replace", side_effect=observe_then_publish) as publish:
            jsonio.write_json_atomic(self.path, {"ready": True})
        publish.assert_called_once()
        self.assertEqual(jsonio.read_json(self.path), {"ready": True})
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_atomic_failure_does_not_publish_partial_output_or_leave_temp(self):
        self.path.write_bytes(b"prior")
        with self.assertRaises(ValueError):
            jsonio.write_json_atomic(self.path, {"key": [1, float("nan")]})
        self.assertEqual(self.path.read_bytes(), b"prior")
        with patch.object(jsonio.os, "replace", side_effect=OSError("replacement failed")):
            with self.assertRaisesRegex(OSError, "replacement failed"):
                jsonio.write_json_atomic(self.path, {"key": [1, 2]})
        self.assertEqual(self.path.read_bytes(), b"prior")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_pretty_sorted_ascii_default_and_custom_encoder(self):
        data = {"臺": object(), "a": False}
        n = jsonio.write_json_atomic(self.path, data, ensure_ascii=True, sort_keys=True,
                                     indent=2, newline=True, default=lambda _: "ok")
        self.assertEqual(self.path.read_bytes(), b'{\n  "a": false,\n  "\\u81fa": "ok"\n}\n')
        self.assertEqual(n, self.path.stat().st_size)

    def test_legacy_writer_bytes_and_return_contracts(self):
        from atlas.scripts import build_valuation_us
        from scripts import (build_breadth, build_conservative_pe, build_rates, build_themes,
                             check_data_freshness, render_sec_q4_eps_poc_report, universe_cache)
        from scripts.breadth_signals import daily
        from scripts import repair_kline_archive
        import report_json
        import report_metrics

        data = {"z": "台北", "a": [1, None]}
        compact = '{"z":"台北","a":[1,null]}'
        pretty = '{\n  "z": "台北",\n  "a": [\n    1,\n    null\n  ]\n}\n'
        with patch.object(render_sec_q4_eps_poc_report, "REPORT", self.folder):
            cases = [
                (build_breadth.write_json_atomic, compact, None),
                (universe_cache.write_json, compact, None),
                (daily.write_json_atomic, compact, None),
                (build_rates.write_atomic, compact + '\n', 'bytes'),
                (build_themes.write_atomic, compact + '\n', 'bytes'),
                (build_valuation_us.write_atomic, compact + '\n', 'bytes'),
                (build_conservative_pe.write_json, '{"z": "台北", "a": [1, null]}\n', None),
                (check_data_freshness.write_json, '{"a": [1, null], "z": "台北"}\n', None),
                (repair_kline_archive.write_json, pretty, None),
                (render_sec_q4_eps_poc_report.write_json, pretty, None),
                (report_json.write_json_atomic, compact, self.path),
            ]
            for write, expected, result in cases:
                with self.subTest(module=write.__module__):
                    encoded = expected.encode('utf-8')
                    self.assertEqual(write(self.path, data), len(encoded) if result == 'bytes' else result)
                    self.assertEqual(self.path.read_bytes(), encoded)
                    self.path.unlink()
            path = report_metrics.write_universe_json(data, str(self.folder))
            self.assertEqual(path, str(self.folder / 'universe.json'))
            self.assertEqual(Path(path).read_bytes(), compact.encode("utf-8"))

    def test_existing_renderer_file_does_not_gain_permissions_on_atomic_replace(self):
        from scripts import render_sec_q4_eps_poc_report as renderer

        self.path.write_text("prior", encoding="utf-8")
        self.path.chmod(0o600)
        with patch.object(renderer, "REPORT", self.folder):
            renderer.write_json(self.path.name, {})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_nonfinite_cleaners_and_default_serializers_are_specific_to_each_caller(self):
        import report_json
        import report_metrics
        from scripts import build_rates, build_themes, build_conservative_pe
        from atlas.scripts import build_valuation_us

        class LegacyValue:
            def __str__(self):
                return '標記'

        data = {"p": float("nan")}
        for write in (build_rates.write_atomic, build_conservative_pe.write_json):
            with self.subTest(write=write), self.assertRaises(ValueError):
                write(self.path, data)
        for write in (build_themes.write_atomic, build_valuation_us.write_atomic):
            self.assertEqual(write(self.path, data), 10)
            self.assertEqual(self.path.read_bytes(), b'{"p":NaN}\n')
        self.assertEqual(report_json.write_json_atomic(str(self.path), {**data, "q": LegacyValue()}),
                         str(self.path))
        self.assertEqual(self.path.read_bytes(), '{"p":null,"q":"標記"}'.encode())
        path = report_metrics.write_universe_json(data, self.folder)
        self.assertEqual(Path(path).read_bytes(), b'{"p":null}')

    def test_mkdir_bare_names_and_dict_only_read_remain_caller_policies(self):
        from atlas.scripts import build_valuation_us
        from scripts import build_conservative_pe, build_rates, build_themes

        with self.assertRaises(FileNotFoundError):
            build_conservative_pe.write_json(self.folder / 'missing' / 'file', {})
        cwd = os.getcwd()
        try:
            os.chdir(self.folder)
            for write in (build_themes.write_atomic, build_valuation_us.write_atomic):
                with self.assertRaises(FileNotFoundError):
                    write("bare.json", [])
            self.assertEqual(build_rates.write_atomic("bare.json", []), 3)
            self.assertIsNone(build_rates.read_json("bare.json"))
            self.assertEqual(build_valuation_us.read_json("bare.json"), [])
        finally:
            os.chdir(cwd)
