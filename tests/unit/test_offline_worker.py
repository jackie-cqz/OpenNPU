"""Check cache lifetimes in the single-pass, in-process transport mock."""
from pathlib import Path
import tempfile
import unittest

from opennpu import manifest
from opennpu.mock import OfflineWorker


# The demo's second stage has matching FP32 input and output layouts.
STAGE = Path(__file__).resolve().parents[2] / "examples/offline_demo/stages/stage_001"


class OfflineWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = OfflineWorker(["--mock", "--ports", "6"], 300, root=STAGE.parents[1])
        self.addCleanup(self.worker.close)
        self.task = manifest.read_doc(STAGE / "task.json")
        self.load_args = dict(task_json=STAGE / "task.json", image_path=STAGE / "image.bin",
                              expected_task_sha256=manifest.digest(STAGE / "task.json"),
                              expected_image_sha256=self.task["image_sha256"])

    def load(self, stage, *pins):
        self.worker.request("load_stage", stage_id=stage, pinned_stages=pins, **self.load_args)

    def execute(self, stage, *, output_path=None, **source):
        slot = self.task["inputs"][0]
        patches = [dict(offset=slot["address"], bytes=slot["bytes"], **source)] if source else []
        return self.worker.request("run_stage", stage_id=stage, tag=self.task["task_tag"],
                                   power=False, output_path=output_path, patches=patches)

    def test_long_chain_releases_images_and_consumed_outputs(self):
        self.load("0")
        self.execute("0")
        for i in range(1, 64):
            stage, previous = str(i), str(i - 1)
            self.load(stage, previous)
            self.assertEqual(set(self.worker.outputs), {previous})
            self.execute(stage, from_stage=previous)
            self.assertEqual(len(self.worker.stages), 0)
            self.assertEqual(set(self.worker.outputs), {previous, stage})

    def test_pinned_output_survives_until_its_last_consumer(self):
        self.load("root")
        self.execute("root")
        self.load("left", "root")
        self.execute("left", from_stage="root")
        self.load("middle", "root", "left")
        self.execute("middle", from_stage="left")
        self.load("right", "root")
        self.assertEqual(set(self.worker.outputs), {"root"})
        self.execute("right", copy_from_stage="root")

    def test_file_patches_need_no_cached_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "result.bin"
            self.load("a")
            first = self.execute("a", output_path=output)
            self.load("b")
            self.assertEqual(len(self.worker.outputs), 0)
            self.assertEqual(output.read_bytes(), bytes(self.task["output_bytes"]))
            second = self.execute("b", path=output)
            self.assertEqual(first["output_sha256"], manifest.digest(output))
            self.assertEqual(second["output_sha256"], first["output_sha256"])

    def test_missing_or_released_producer_is_rejected(self):
        self.load("a")
        self.execute("a")
        with self.assertRaisesRegex(ValueError, "missing live producer"):
            self.load("b", "missing")
        self.assertIn("a", self.worker.outputs)
        self.load("b")
        with self.assertRaisesRegex(ValueError, "missing live producer"):
            self.execute("b", from_stage="a")
