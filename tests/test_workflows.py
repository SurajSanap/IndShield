import os
import re
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ["DATABASE_URL"] = "sqlite://"

from app import Alert, app, db, persist_incident


class CoreWorkflowsTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False, CAMERA_SOURCES={})
        with app.app_context():
            db.create_all()
        self.addCleanup(self.reset_db)
        self.client = app.test_client()

    @staticmethod
    def reset_db():
        with app.app_context():
            db.drop_all()

    def token(self, url):
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        return re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)

    def post(self, action, form, **data):
        return self.client.post(action, data={"_csrf": self.token(form), **data})

    def sign_in(self, name="operator"):
        email = f"{name}@example.com"
        self.assertEqual(self.post("/register", "/register", name=name, email=email,
                                   password="workshop-pass").location, "/login")
        self.assertEqual(self.post("/login", "/login", email=email.upper(),
                                   password="workshop-pass").location, "/dashboard")

    def test_authentication_and_camera_controls(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        self.assertEqual(self.client.post("/register", data={}).status_code, 400)
        self.sign_in()
        self.assertEqual(self.post("/get_cam_details", "/manage_camera", Cam_id="0", fire="on").status_code, 302)
        self.assertIn("video_feed/0", self.client.get("/dashboard").text)
        self.assertEqual(self.post("/get_cam_details", "/manage_camera", Cam_id="unconfigured.example").status_code, 302)
        self.assertEqual(self.client.get("/video_feed/unconfigured.example").status_code, 404)
        self.assertEqual(self.client.get("/delete_camera/1").status_code, 405)
        self.assertEqual(self.client.post("/delete_camera/1").status_code, 400)
        self.assertEqual(self.post("/delete_camera/1", "/manage_camera").status_code, 302)
        self.assertNotIn("video_feed/0", self.client.get("/dashboard").text)

    def test_public_complaint_intake_and_private_attachment(self):
        self.sign_in()
        self.assertIn("/complaint/1", self.client.get("/complaints").text)
        self.assertEqual(self.client.get("/complaint/9999").status_code, 404)
        self.assertEqual(self.post("/logout", "/dashboard").status_code, 302)
        response = self.post("/1/submit_complaint_submited", "/complaint/1", fullName="Worker",
                             email="worker@example.com", alertType="Normal complaint", description="Loose cable",
                             file=(BytesIO(b"inspection notes"), "notes.txt"))
        self.assertEqual(response.location, "/complaint/1")
        self.sign_in("second")
        self.assertNotIn("Loose cable", self.client.get("/complaints").text)
        self.assertEqual(self.client.get("/complaints/1/attachment").status_code, 404)
        self.assertEqual(self.post("/delete/1", "/complaints").status_code, 404)
        self.assertEqual(self.post("/logout", "/dashboard").status_code, 302)
        self.post("/login", "/login", email="operator@example.com", password="workshop-pass")
        self.assertIn("Loose cable", self.client.get("/complaints").text)
        attachment = self.client.get("/complaints/1/attachment")
        self.assertEqual(attachment.data, b"inspection notes")
        self.assertIn("attachment;", attachment.headers["Content-Disposition"])

    def test_manual_fire_report_is_persisted(self):
        self.sign_in()
        self.assertEqual(self.post("/fire-detected", "/dashboard").status_code, 201)
        with app.app_context():
            self.assertEqual(Alert.query.one().alert_type, "Manual fire report")

    def test_incidents_are_throttled_per_camera(self):
        self.sign_in()
        self.assertTrue(persist_incident(1, "entrance", "Fire detected", b"snapshot"))
        self.assertFalse(persist_incident(1, "entrance", "Fire detected", b"snapshot"))
        self.assertTrue(persist_incident(1, "loading-bay", "Fire detected", b"snapshot"))
        with app.app_context():
            self.assertEqual(Alert.query.count(), 2)

    def test_feed_closes_capture_and_reports_offline(self):
        import numpy as np

        self.sign_in()
        self.post("/get_cam_details", "/manage_camera", Cam_id="0")
        capture = Mock()
        capture.read.side_effect = [(True, np.zeros((80, 120, 3), dtype=np.uint8)), (False, None)]
        with patch("models.camera_monitor.open_capture", return_value=capture):
            response = self.client.get("/video_feed/0")
            self.assertTrue(response.data.startswith(b"--frame\r\nContent-Type: image/jpeg"))
            response.close()
            capture.release.assert_called()
            capture.isOpened.return_value = False
            self.assertEqual(self.client.get("/video_feed/0").status_code, 503)

    def test_motion_upload_processes_and_protects_download(self):
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("Vision dependencies are missing")
        with TemporaryDirectory() as directory:
            app.config["UPLOAD_FOLDER"] = Path(directory) / "videos"
            source = Path(directory) / "source.mp4"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 12, (96, 64))
            self.assertTrue(writer.isOpened())
            try:
                writer.write(np.zeros((64, 96, 3), dtype=np.uint8))
            finally:
                writer.release()

            self.sign_in()
            self.assertEqual(self.post("/upload_file", "/upload",
                                       file=(BytesIO(source.read_bytes()), "source.mp4")).status_code, 302)
            page = self.client.get("/upload")
            result = re.search(r'/videos/[\da-f-]+', page.text).group()
            download = self.client.get(result)
            self.assertTrue(download.data.startswith(b"RIFF"))
            download.close()
            self.post("/logout", "/dashboard")
            self.sign_in("second")
            self.assertEqual(self.client.get(result).status_code, 404)
