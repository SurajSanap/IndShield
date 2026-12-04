import unittest
from unittest.mock import Mock, patch

import numpy as np

from models.camera_monitor import CameraMonitor, Confirmation
from models.detection import Detection
from models.pose_detection import PoseEmergencyDetector


class DetectionBehaviorTest(unittest.TestCase):
    def test_confirmation_requires_consecutive_frames_and_resets(self):
        gate = Confirmation(3)
        series = [True, True, False, True, True, True, True, False, True, True, True]
        self.assertEqual([gate.process(found) for found in series],
                         [False, False, False, False, False, True, False, False, False, False, True])

    def test_ppe_monitor_logs_missing_equipment_and_clears_boxes(self):
        present = Detection((10, 30, 40, 60), "Hardhat", 0.9)
        missing = Detection((10, 30, 40, 60), "NO-Hardhat", 0.9)
        model = Mock()
        model.predict.side_effect = [[present], [missing], [missing], [missing], []]
        frame = np.zeros((80, 100, 3), dtype=np.uint8)
        with patch("models.camera_monitor.get_detector", return_value=model):
            monitor = CameraMonitor("entrance", ["gear"])
            for _ in range(3):
                self.assertEqual(monitor.process(frame)[1], [])
            self.assertEqual(monitor.process(frame)[1], ["Missing safety gear"])
            output, incidents = monitor.process(frame)
            self.assertEqual(incidents, [])
            self.assertTrue(np.array_equal(frame, output))

    def test_zone_uses_the_bottom_center_and_camera_specific_polygon(self):
        model = Mock()
        model.predict.return_value = [
            Detection((45, 5, 55, 65), "person", 0.9),
            Detection((0, 0, 15, 20), "person", 0.9),
        ]
        config = {"people_regions": {"gate": [[.25, .5], [.75, .5], [.75, .9], [.25, .9]]},
                  "confirmation_frames": 1}
        with (patch("models.camera_monitor.get_detector", return_value=model),
              patch("models.camera_monitor.load_config", return_value=config),
              patch("models.camera_monitor.draw_box") as draw):
            monitor = CameraMonitor("gate", ["people"])
            _, incidents = monitor.process(np.zeros((100, 100, 3), dtype=np.uint8))
            self.assertEqual(incidents, ["Restricted zone entry"])
            self.assertEqual(draw.call_args.args[1], (45, 5, 55, 65))
            draw.assert_called_once()

    def test_pose_restarts_after_a_lost_subject(self):
        candidate = Detection((0, 0, 20, 60), "Hands raised", .95)
        model = Mock()
        model.raised_hands.side_effect = [[candidate], [], [candidate], [candidate], [candidate]]
        with patch("models.pose_detection.monotonic", side_effect=[0, 6, 9, 11]):
            monitor = PoseEmergencyDetector(model)
            self.assertEqual([monitor.process(None)[1] for _ in range(5)],
                             [False, False, False, False, True])
