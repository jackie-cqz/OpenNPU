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
from examples.compare_stage_references import classify

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
DEMO = EXAMPLES / "offline_demo"


def compile_example(root, name, *, delta=0, activation="Relu", max_ops=1, shape=(1, 16), multi=False):
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    x = -np.ones(shape, dtype=np.float32)
    bias = np.ones(shape[-1], dtype=np.float32)
    if delta:
        bias[2] += delta
    outputs = ("a", "y") if multi else ("y",)
    graph = helper.make_graph(
        [helper.make_node(activation, ["x"], ["a"]), helper.make_node("Add", ["a", "bias"], ["y"])],
        "stage_comparison",
        [helper.make_tensor_value_info("x", TensorProto.FLOAT, x.shape)],
        [helper.make_tensor_value_info(key, TensorProto.FLOAT, x.shape) for key in outputs],
        [numpy_helper.from_array(bias, "bias")],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    onnx.save(model, root / "model.onnx")
    np.save(root / "x.npy", x)
    compile_model(onnx=root / "model.onnx", inputs=root / "x.npy", out=root / name,
                  quant="int8", max_stage_ops=max_ops)
    return root / name


class StageComparisonTests(unittest.TestCase):
    def compare(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-B", EXAMPLES / "compare_stage_references.py", *args],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def test_offline_demo(self):
        report = self.compare(DEMO, DEMO)
        self.assertNotIn("classification", report)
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
                                   ("ops", dict(activation="Abs")), ("shapes", dict(shape=(1, 32)))):
                with self.subTest(field=field):
                    other = compile_example(Path(tmp), field, **options)
                    error = self.compare(baseline, other, code=2)
                    self.assertIn(field, error["detail"])

    @unittest.skipUnless(importlib.util.find_spec("onnx"), "onnx not installed")
    def test_top1_with_padded_scores_and_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = compile_example(root, "baseline", shape=(1, 10))
            candidate = compile_example(root, "candidate", shape=(1, 10), delta=1)
            # The baseline has ten tied logits. The candidate lifts class 2.
            np.save(root / "labels.npy", np.array([2], dtype=np.uint8))
            logits = np.ones((1, 10), dtype=np.float32)
            logits[0, 2] = 2
            np.save(root / "fp32.npy", logits)
            report = self.compare(baseline, candidate, "--labels", root / "labels.npy",
                                  "--reference-logits", root / "fp32.npy")
            scores = report["classification"]
            self.assertEqual(scores["stage"], "stage_001")
            self.assertEqual((scores["samples"], scores["classes"]), (1, 10))
            self.assertEqual((scores["baseline_top1"], scores["candidate_top1"]), (0, 1))
            self.assertEqual((scores["top1_delta"], scores["flips"], scores["agreement"]), (1, 1, 0))
            self.assertEqual(scores["reference_top1"], 1)
            self.assertEqual(scores["baseline_vs_reference"]["max_abs_diff"], 1)
            self.assertEqual(scores["candidate_vs_reference"]["mismatches"], 0)
            self.assertEqual(scores["candidate_vs_reference"]["agreement"], 1)

    def test_provided_logits_flip_breakdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels = root / "labels.npy"
            np.save(labels, [0, 0, 0, 2, 0, 0])
            logits = np.eye(4, dtype=np.float32)
            # Include one unchanged correct and one unchanged incorrect prediction.
            np.save(root / "base.npy", logits[[1, 0, 1, 2, 3, 2]])
            np.save(root / "cand.npy", logits[[0, 1, 2, 2, 3, 0]])
            np.save(root / "ref.npy", logits[[0, 0, 0, 2, 0, 0]])
            report = self.compare("--logits", root / "base.npy", root / "cand.npy",
                                  "--labels", labels, "--reference-logits", root / "ref.npy")
            self.assertEqual(report["scope"], "provided_logits")
            self.assertEqual(report["alignment"], "same_order_assumed")
            self.assertNotIn("stages", report)
            scores = report["classification"]
            self.assertIsNone(scores["stage"])
            self.assertEqual(scores["reference_top1"], 1)
            counts = (scores["corrected"], scores["regressed"], scores["both_wrong_changed"])
            self.assertEqual(counts, (2, 1, 1))
            self.assertEqual(scores["flips"], sum(counts))
            self.assertAlmostEqual(scores["agreement"], 2 / 6)
            self.assertEqual(scores["top1_delta"], 1 / 6)

    def test_provided_logits_require_opt_in_and_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            logits, labels = Path(tmp) / "scores.npy", Path(tmp) / "labels.npy"
            np.save(logits, np.eye(3, dtype=np.float32))
            np.save(labels, np.arange(3))
            self.compare(logits, logits, "--labels", labels, code=2)
            error = self.compare("--logits", logits, logits, code=2)
            self.assertIn("requires --labels", error["detail"])
            report = self.compare("--logits", logits, logits, "--labels", labels)
            self.assertEqual(report["classification"]["candidate_top1"], 1)
            self.assertNotIn("reference_top1", report["classification"])
            np.savez(Path(tmp) / "scores.npz", scores=np.eye(3))
            error = self.compare("--logits", logits, Path(tmp) / "scores.npz", "--labels", labels, code=2)
            self.assertIn("one .npy array", error["detail"])

    def test_reject_invalid_logit_pairs(self):
        good = np.ones((2, 3), dtype=np.float32)
        empty = good[:0]
        for a, b in ((empty, empty), (good, good[:1]), (good.astype(str), good),
                     (good, good.astype(complex)), (good * np.nan, good), (good, good * np.inf)):
            with self.assertRaisesRegex(ValueError, "classification requires"):
                classify("main", a, b, None, None)

    def test_labels_and_logits_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            labels, logits = Path(tmp) / "labels.npy", Path(tmp) / "ref.npy"
            ids = np.arange(16)
            for bad in (ids.reshape(16, 1), ids.astype(float), ids - 1, ids + 49):
                np.save(labels, bad)
                self.assertIn("label", self.compare(DEMO, DEMO, "--labels", labels, code=2)["detail"])
            np.save(labels, ids)
            scores = self.compare(DEMO, DEMO, "--labels", labels)["classification"]
            self.assertEqual((scores["agreement"], scores["flips"], scores["top1_delta"]), (1, 0, 0))
            self.assertNotIn("reference_top1", scores)
            error = self.compare(DEMO, DEMO, "--reference-logits", logits, code=2)
            self.assertIn("requires --labels", error["detail"])
            for bad in (np.zeros((16, 64)), np.zeros((64, 16), np.float32),
                        np.full((16, 64), np.nan, np.float32)):
                np.save(logits, bad)
                error = self.compare(DEMO, DEMO, "--labels", labels, "--reference-logits", logits, code=2)
                self.assertIn("finite float32", error["detail"])

    @unittest.skipUnless(importlib.util.find_spec("onnx"), "onnx not installed")
    def test_reject_non_classifier_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            np.save(root / "labels.npy", np.array([0]))
            for name, kwargs in (("multi", dict(multi=True)), ("scalar", dict(shape=(1, 1))),
                                 ("tensor", dict(shape=(1, 1, 16))), ("rows", dict(shape=(1, 16, 2, 2)))):
                with self.subTest(name=name):
                    bundle = compile_example(root, name, **kwargs)
                    error = self.compare(bundle, bundle, "--labels", root / "labels.npy", code=2)
                    self.assertIn("classification requires", error["detail"])
