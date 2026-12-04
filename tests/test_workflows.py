import os
import re
import unittest
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ["DATABASE_URL"] = "sqlite://"

from app import Alert, Camera, DesktopCameraSource, DesktopCameraStream, Employee, app, db, persist_incident


class CoreWorkflowsTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False, CAMERA_SOURCES={},
                          OPEN_REGISTRATION=True, GEMINI_API_KEY="", DESKTOP_MODE=False)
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

    def post(self, route, form, **data):
        return self.client.post(route, data={"_csrf": self.token(form), **data})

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

    def test_desktop_workspace_and_multiple_cameras(self):
        app.config["DESKTOP_MODE"] = True
        self.assertEqual(self.client.get("/").location, "/register")
        self.sign_in()
        self.assertEqual(self.client.get("/register").location, "/login")
        self.assertIn("Add your first camera", self.client.get("/dashboard").text)
        self.assertEqual(self.client.get("/manage_camera").location, "/desktop/camera")
        for path in ("/notifications", "/analytics", "/complaints", "/upload", "/face_auth", "/chatbot", "/about"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        stream = "http://192.168.1.40:8080/video"
        with patch("models.desktop_camera.read_preview", return_value="640 × 480") as preview:
            tested = self.post("/desktop/camera", "/desktop/camera", source_kind="ip",
                               source_ip="192.168.1.40", source_port="8080", action="test")
            self.assertIn("Camera connected", tested.text)
            with app.app_context():
                self.assertEqual(Camera.query.count(), 0)
            saved = self.post("/desktop/camera", "/desktop/camera", source="192.168.1.40:8080",
                              action="save", fire="on", pose="on")
            self.assertEqual(saved.location, "/dashboard")
            preview.assert_called_with(stream)
            self.assertIn("video_feed/Network%20camera%201", self.client.get("/dashboard").text)
            saved = self.post("/desktop/camera", "/desktop/camera", source="0", action="save")
            self.assertEqual(saved.location, "/desktop/camera")
            duplicate = self.post("/desktop/camera", "/desktop/camera", source="0", action="save")
            self.assertEqual(duplicate.status_code, 422)
            edit = "/desktop/camera?edit=1"
            self.assertIn(stream, self.client.get(edit).text)
            preview.reset_mock()
            saved = self.post(edit, edit, source=stream, action="save", pose="on")
            self.assertEqual(saved.location, "/desktop/camera")
            preview.assert_not_called()
        with app.app_context():
            self.assertEqual([camera.Cam_id for camera in Camera.query.order_by(Camera.id)], ["Network camera 1", "0"])
            self.assertTrue(db.session.get(Camera, 1).pose_alert)
            self.assertEqual(DesktopCameraStream.query.one().url, stream)
        self.assertEqual(self.post("/delete_camera/1", "/desktop/camera").location, "/manage_camera")
        with app.app_context():
            self.assertEqual(DesktopCameraStream.query.count(), 0)
            self.assertEqual(Camera.query.one().Cam_id, "0")

    def test_desktop_legacy_camera_can_be_edited(self):
        app.config["DESKTOP_MODE"] = True
        self.sign_in()
        old_url = "http://192.168.1.40:8080/video"
        with app.app_context():
            db.session.add(Camera(user_id=1, Cam_id="Network camera"))
            db.session.add(DesktopCameraSource(user_id=1, url=old_url))
            db.session.commit()
        edit = "/desktop/camera?edit=1"
        self.assertIn(old_url, self.client.get(edit).text)
        result = self.post(edit, edit, source=old_url, action="save", pose="on")
        self.assertEqual(result.location, "/desktop/camera")
        with app.app_context():
            self.assertEqual(DesktopCameraSource.query.count(), 0)
            self.assertEqual(DesktopCameraStream.query.one().url, old_url)
            self.assertEqual(Camera.query.one().Cam_id, "Network camera")

    def test_desktop_blocks_unavailable_and_nonlocal_sources(self):
        app.config["DESKTOP_MODE"] = True
        self.sign_in()
        with patch("models.desktop_camera.read_preview", return_value=None) as preview:
            invalid = self.post("/desktop/camera", "/desktop/camera", source="http://8.8.8.8/video", action="save")
            self.assertEqual(invalid.status_code, 422)
            preview.assert_not_called()
            unavailable = self.post("/desktop/camera", "/desktop/camera", source="0", action="save")
            self.assertEqual(unavailable.status_code, 422)
        with app.app_context():
            self.assertEqual(Camera.query.count(), 0)

    def test_configured_ip_saves_and_reuses_the_camera_alias(self):
        self.sign_in()
        app.config["CAMERA_SOURCES"] = {"phone": "http://camera-user:camera-password@192.0.2.5:8080/private-stream"}
        page = self.client.get("/manage_camera")
        self.assertIn('value="192.0.2.5"', page.text)
        self.assertNotIn("camera-password", page.text)
        self.assertNotIn("private-stream", page.text)
        response = self.post("/get_cam_details", "/manage_camera", source_kind="ip", source_ip="192.0.2.5",
                             source_port="8080", fire="on")
        self.assertEqual(response.location, "/manage_camera")
        response = self.post("/get_cam_details", "/manage_camera", Cam_id="192.0.2.5:8080")
        self.assertEqual(response.location, "/manage_camera")
        with app.app_context():
            camera = Camera.query.one()
            self.assertEqual(camera.Cam_id, "phone")
            self.assertFalse(camera.fire_detection)

    def test_unconfigured_or_ambiguous_ips_keep_the_form_values(self):
        self.sign_in()
        app.config["CAMERA_SOURCES"] = {"first": "http://192.0.2.5:8080/first",
                                        "second": "http://192.0.2.5:8080/second"}
        for address, port, message in [
            ("192.0.2.6", "8080", "not configured"),
            ("192.0.2.5", "8080", "More than one stream"),
            ("192.0.2.5", "65536", "port from 1 to 65535"),
        ]:
            with self.subTest(address=address, port=port):
                response = self.post("/get_cam_details", "/manage_camera", source_kind="ip", source_ip=address,
                                     source_port=port, fire="on")
                self.assertEqual(response.status_code, 422)
                self.assertIn(message, response.text)
                self.assertIn(f'value="{address}"', response.text)
                self.assertIn(f'value="{port}"', response.text)
                self.assertIn('name="fire" checked', response.text)
        with app.app_context():
            self.assertEqual(Camera.query.count(), 0)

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

    def test_analytics_is_private_and_exports_only_the_last_week(self):
        self.assertEqual(self.client.get("/analytics").status_code, 302)
        self.sign_in()
        now = datetime.now()
        with app.app_context():
            db.session.add_all([
                Alert(user_id=1, date_time=now, alert_type="Restricted zone entry"),
                Alert(user_id=1, date_time=now - timedelta(days=8), alert_type="Old entry"),
                Alert(user_id=2, date_time=now, alert_type="Other account entry"),
            ])
            db.session.commit()
        page = self.client.get("/analytics")
        self.assertIn("Restricted zone entry", page.text)
        self.assertNotIn("Other account entry", page.text)
        export = self.client.get("/analytics/export.csv")
        self.assertIn(f"{now.date()},Restricted zone entry,1", export.text)
        self.assertNotIn("Other account entry", export.text)
        self.assertNotIn("Old entry", export.text)

    def test_chat_has_an_account_only_local_fallback(self):
        self.assertEqual(self.client.get("/chatbot").status_code, 302)
        self.sign_in()
        token = self.token("/chatbot")
        with patch("app.assistant_limiter.allow", return_value=True):
            response = self.client.post("/chatbot/api", json={"message": "How do I add a camera?"},
                                        headers={"X-CSRF-Token": token})
            self.assertEqual(response.json["source"], "local")
            self.assertIn("webcam", response.json["response"])
            app.config["GEMINI_API_KEY"] = "test-token"
            with patch("app.gemini_answer", return_value="Open Cameras.") as assistant:
                response = self.client.post("/chatbot/api", json={"message": "How do I add a camera?"},
                                            headers={"X-CSRF-Token": token})
                self.assertEqual(response.json["source"], "gemini")
                assistant.assert_called_once()
        self.assertEqual(self.client.post("/chatbot/api", json={"message": "cameras"}).status_code, 400)

    def test_employee_enrollment_and_deletion_are_account_owned(self):
        self.sign_in()
        with (patch("app.recognition_ready", return_value=True),
              patch("models.face_auth.FaceEngine") as engine):
            engine.return_value.enroll.return_value = bytes(512)
            response = self.post("/upload_employee", "/upload_employee", name="Test employee", consent="on",
                                 image=(BytesIO(b"portrait"), "portrait.jpg"))
            self.assertEqual(response.location, "/manage_employees")
        self.assertIn("Test employee", self.client.get("/manage_employees").text)
        self.post("/logout", "/dashboard")
        self.sign_in("second")
        self.assertNotIn("Test employee", self.client.get("/manage_employees").text)
        self.assertEqual(self.post("/employees/1/delete", "/dashboard").status_code, 404)
        self.post("/logout", "/dashboard")
        self.post("/login", "/login", email="operator@example.com", password="workshop-pass")
        self.assertEqual(self.post("/employees/1/delete", "/manage_employees").status_code, 302)
        with app.app_context():
            self.assertEqual(Employee.query.count(), 0)

    def test_registration_can_be_closed(self):
        app.config["OPEN_REGISTRATION"] = False
        self.assertEqual(self.client.get("/register").location, "/login")
        self.assertNotIn("Get started", self.client.get("/").text)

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
