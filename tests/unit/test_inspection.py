"""Offline bundle inspection uses verified files and scheduled work counts."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from opennpu import cli, manifest
from opennpu.inspection import inspect_bundle


DEMO = Path(__file__).resolve().parents[2] / "examples" / "offline_demo"


class InspectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = shutil.copytree(DEMO, Path(temp.name) / "bundle")
        self.stages = sorted((self.root / "stages").glob("*/schedule.json"))

    def pin(self):
        (self.root / "SHA256SUMS").write_text("".join(
            f"{manifest.digest(path)}  {name}\n" for name, path in manifest.files(self.root)
        ), encoding="utf-8")

    def edit(self, stage, **changes):
        path = self.stages[stage]
        data = manifest.read_doc(path)
        data["matrix"]["real_w8a8_int8"].update(changes)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_cli_demo(self):
        before = {name: manifest.digest(p) for name, p in manifest.files(self.root)}
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["inspect", str(self.root), "--by-stage"]), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["stages"], 2)
        self.assertEqual(report["requested_quant"], "bf16")
        self.assertEqual(report["totals"]["macs"], {"bf16": 65536, "int8": 0, "w4": 0})
        self.assertEqual(report["totals"]["op2_count"]["bf16"], 1)
        self.assertEqual(report["totals"]["bus_wire_bytes"], 22576)
        self.assertEqual(report["image_bytes"], sum(p.with_name("image.bin").stat().st_size
                                                    for p in self.stages))
        self.assertEqual([row["counters"]["bus_wire_bytes"] for row in report["by_stage"]],
                         [14336, 8240])
        self.assertEqual(before, {name: manifest.digest(p) for name, p in manifest.files(self.root)})

    def test_shares_weighted_by_macs(self):
        # Synthetic schedule counters exercise aggregation independently of quantization.
        self.edit(1, final_int8_macs=32768, final_w4_macs=32768, final_total_macs=65536,
                  final_int8_op2_count=2, final_w4_op2_count=1)
        self.edit(0, final_bf16_macs=196608, final_total_macs=196608)
        self.pin()
        report = inspect_bundle(self.root)
        self.assertNotIn("by_stage", report)
        self.assertEqual(report["totals"]["mac_share_pct"], {"bf16": 75, "int8": 12.5, "w4": 12.5})
        self.assertEqual(report["totals"]["op2_count"], {"bf16": 1, "int8": 2, "w4": 1})

    def test_zero_macs_and_missing_schedule_are_distinct(self):
        self.edit(0, final_bf16_macs=0, final_total_macs=0, final_bf16_op2_count=0)
        self.pin()
        totals = inspect_bundle(self.root)["totals"]
        self.assertEqual(totals["total_macs"], 0)
        self.assertTrue(all(v is None for v in totals["mac_share_pct"].values()))
        self.stages[1].unlink()
        self.pin()
        report = inspect_bundle(self.root, by_stage=True)
        self.assertIsNone(report["totals"])
        self.assertEqual(report["missing_counters"], ["stages/stage_001/task.json"])
        self.assertIsNone(report["by_stage"][1]["counters"])

    def test_invalid_schedule(self):
        self.stages[1].write_text('{"matrix":null}', encoding="utf-8")
        self.pin()
        with self.assertRaisesRegex(ValueError, "invalid matrix schedule"):
            inspect_bundle(self.root)

    def test_verification_precedes_counter_validation(self):
        self.edit(0, final_total_macs=99)
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            inspect_bundle(self.root)
        self.pin()
        with self.assertRaisesRegex(ValueError, "inconsistent MAC total"):
            inspect_bundle(self.root)
        for value in (True, -1, 2.5):
            with self.subTest(value=value):
                self.edit(0, final_int8_macs=value)
                self.pin()
                with self.assertRaisesRegex(ValueError, "invalid final_int8_macs"):
                    inspect_bundle(self.root)
