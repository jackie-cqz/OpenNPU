"""End-to-end tests for the offline stage reference example."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from opennpu import compile_model

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
DEMO = EXAMPLES / "offline_demo"


def compile_example(root, name, *, delta=0, activation="Relu", max_ops=1, width=16):
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    x = -np.ones((1, width), dtype=np.float32)
    bias = np.ones(width, dtype=np.float32)
    bias[2] += delta
    graph = helper.make_graph(
        [helper.make_node(activation, ["x"], ["a"]), helper.make_node("Add", ["a", "bias"], ["y"])],
        "stage_comparison",
        [helper.make_tensor_value_info("x", TensorProto.FLOAT, x.shape)],
        [helper.make_tensor_value_info("y", TensorProto.FLOAT, x.shape)],
        [numpy_helper.from_array(bias, "bias")],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    onnx.save(model, root / "model.onnx")
    np.save(root / "x.npy", x)
    compile_model(onnx=root / "model.onnx", inputs=root / "x.npy", out=root / name,
                  quant="int8", max_stage_ops=max_ops)
    return root / name


class StageComparisonTests(unittest.TestCase):
    def compare(self, baseline, candidate, code=0):
        result = subprocess.run(
            [sys.executable, "-B", EXAMPLES / "compare_stage_references.py", baseline, candidate],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def test_offline_demo(self):
        report = self.compare(DEMO, DEMO)
        self.assertIsNone(report["first_differing_stage"])
        self.assertEqual(len(report["stages"]), 2)
        for row in report["stages"]:
            self.assertTrue(row["same_bytes"])
            self.assertEqual(row["mismatches"], 0)

    def test_tampered_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = shutil.copytree(DEMO, Path(tmp) / "other")
            (other / "stages/stage_001/expected.bin").write_bytes(b"changed")
            error = self.compare(DEMO, other, code=2)
            self.assertIn("checksum mismatch", error["detail"])

    @unittest.skipUnless(importlib.util.find_spec("onnx"), "onnx not installed")
    def test_changed_bias_after_zero_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = compile_example(Path(tmp), "baseline")
            candidate = compile_example(Path(tmp), "candidate", delta=1)
            report = self.compare(baseline, candidate)
            self.assertEqual(report["first_differing_stage"], "stage_001")
            first, second = report["stages"]
            self.assertIsNone(first["cosine"])
            self.assertEqual(first["mismatches"], 0)
            self.assertEqual(second["mismatches"], 1)
            self.assertEqual(second["max_abs_diff"], 1)
            self.assertEqual(second["worst"], dict(index=[0, 2], baseline=1, candidate=2))

    @unittest.skipUnless(importlib.util.find_spec("onnx"), "onnx not installed")
    def test_reject_different_partitions_operators_and_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = compile_example(Path(tmp), "baseline")
            for field, options in (("stage counts", dict(max_ops=2)),
                                   ("ops", dict(activation="Abs")), ("shapes", dict(width=32))):
                with self.subTest(field=field):
                    other = compile_example(Path(tmp), field, **options)
                    error = self.compare(baseline, other, code=2)
                    self.assertIn(field, error["detail"])
