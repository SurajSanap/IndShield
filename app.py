import os
import base64
import csv
import json
import secrets
import tempfile
import logging
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta
from io import BytesIO, StringIO
from ipaddress import IPv4Address
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
import requests
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import dotenv_values, load_dotenv

from assistant_service import DEFAULT_MODEL, AssistantLimiter, gemini_answer, local_answer
from models.checkpoints import FACE_CHECKPOINTS

desktop_data = os.getenv("INDSHIELD_DESKTOP_DATA")
if not desktop_data:
    load_dotenv(Path(__file__).with_name(".env"))
integration_settings = dotenv_values(Path(desktop_data) / ".env") if desktop_data else os.environ
logging.basicConfig(level=logging.INFO)

app = Flask(__name__, instance_path=str(Path(desktop_data).resolve()) if desktop_data else None)
app.config.update(
    DESKTOP_MODE=bool(desktop_data),
    SECRET_KEY=(os.getenv("INDSHIELD_DESKTOP_SESSION_KEY") if desktop_data else os.getenv("FLASK_SECRET_KEY"))
        or secrets.token_hex(32),
    SQLALCHEMY_DATABASE_URI="sqlite:///user.db" if desktop_data else os.getenv("DATABASE_URL", "sqlite:///user.db"),
    UPLOAD_FOLDER=Path(app.instance_path) / "videos",
    MAX_CONTENT_LENGTH=100 * 1024 * 1024,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_NAME="indshield_desktop_session" if desktop_data else "session",
    SESSION_COOKIE_SECURE=not desktop_data and os.getenv("SESSION_COOKIE_SECURE") == "1",
    TRUSTED_HOSTS=["127.0.0.1"] if desktop_data else None,
    CAMERA_SOURCES={} if desktop_data else json.loads(os.getenv("INDSHIELD_CAMERA_SOURCES", "{}")),
    OPEN_REGISTRATION=bool(desktop_data) or os.getenv("INDSHIELD_OPEN_REGISTRATION", "1") == "1",
    GEMINI_API_KEY=integration_settings.get("GEMINI_API_KEY") or "",
    GEMINI_MODEL=integration_settings.get("GEMINI_MODEL") or DEFAULT_MODEL,
)

db = SQLAlchemy(app)
migrate = Migrate(app, db)
login_manager = LoginManager(app)
login_manager.login_view = "login"


@app.cli.command("init-db")
def init_db():
    """Create missing tables in the configured database."""
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.create_all()


@app.template_global()
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


@app.before_request
def check_csrf():
    if request.method != "POST":
        return
    expected = session.get("_csrf")
    submitted = request.headers.get("X-CSRF-Token") or request.form.get("_csrf", "")
    if not expected or not secrets.compare_digest(expected.encode(), submitted.encode()):
        abort(400, description="Refresh the page and submit the form again.")


@app.errorhandler(413)
def upload_too_large(_error):
    return "This request exceeds the size limit.", 413


@app.errorhandler(404)
@app.errorhandler(503)
def workspace_error(error):
    if not app.config["DESKTOP_MODE"]:
        return error
    return render_template("desktop_error.html", error=error), error.code


@login_manager.user_loader
def load_user(user_id):
    if user_id.isdecimal():
        return db.session.get(User, int(user_id))
    return None

# Database models
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)  # increased length for hashed passwords
    email = db.Column(db.String(100), unique=True, nullable=False)

class Camera(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    Cam_id = db.Column(db.String(100))
    fire_detection = db.Column(db.Boolean, default=False)
    pose_alert = db.Column(db.Boolean, default=False)
    restricted_zone = db.Column(db.Boolean, default=False)
    safety_gear_detection = db.Column(db.Boolean, default=False)
    region = db.Column(db.Boolean, default=False)


class DesktopCameraSource(db.Model):
    # Previously the Windows app stored one stream per operator.
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    url = db.Column(db.String(2048), nullable=False)


class DesktopCameraStream(db.Model):
    camera_id = db.Column(db.Integer, db.ForeignKey("camera.id"), primary_key=True)
    url = db.Column(db.String(2048), nullable=False)


class Alert(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    date_time = db.Column(db.DateTime)
    alert_type = db.Column(db.String(50))
    frame_snapshot = db.Column(db.LargeBinary)

class complaint(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    full_name = db.Column(db.String(100))
    email = db.Column(db.String(100))
    alert_type = db.Column(db.String(50))
    description = db.Column(db.Text)
    file_data = db.Column(db.LargeBinary)


class IncidentCooldown(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    camera_key = db.Column(db.String(100), primary_key=True)
    alert_type = db.Column(db.String(50), primary_key=True)
    last_seen = db.Column(db.DateTime, nullable=False)


class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    department = db.Column(db.String(100))
    embedding = db.deferred(db.Column(db.LargeBinary, nullable=False))


assistant_limiter = AssistantLimiter()
sms_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fire-sms")
desktop_registration_lock = Lock()
desktop_camera_lock = Lock()
DESKTOP_NETWORK_CAMERA = "Network camera"


@app.template_global()
def registration_open():
    return app.config["OPEN_REGISTRATION"] and (
        not app.config["DESKTOP_MODE"] or User.query.first() is None
    )


def camera_source(camera_id):
    if not camera_id:
        return None
    if camera_id.isascii() and camera_id.isdecimal() and len(camera_id) <= 2:
        return int(camera_id)
    return app.config["CAMERA_SOURCES"].get(camera_id)


def source_for_camera(camera):
    if app.config["DESKTOP_MODE"]:
        stream = db.session.get(DesktopCameraStream, camera.id)
        if stream is None and camera.Cam_id == DESKTOP_NETWORK_CAMERA:
            stream = db.session.get(DesktopCameraSource, camera.user_id)
        if stream is not None:
            return stream.url
    return camera_source(camera.Cam_id)


def network_camera_choices():
    choices = []
    default_ports = {"http": 80, "https": 443, "rtsp": 554, "rtsps": 322}
    for name, source in app.config["CAMERA_SOURCES"].items():
        if not isinstance(source, str):
            continue
        try:
            url = urlsplit(source)
            if url.scheme not in default_ports:
                continue
            address = str(IPv4Address(url.hostname))
            port = url.port if url.port is not None else default_ports[url.scheme]
        except ValueError:
            continue
        if 1 <= port <= 65535:
            choices.append({"name": name, "address": address, "port": port})
    return choices


def resolve_camera_address(address, port, choices):
    try:
        address = str(IPv4Address(address))
        if not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535:
            raise ValueError
    except ValueError as error:
        raise ValueError("Enter a complete IPv4 address and a port from 1 to 65535.") from error
    matches = [item["name"] for item in choices if (item["address"], item["port"]) == (address, int(port))]
    if not matches:
        raise ValueError("This address and port are not configured. Ask your administrator to register the stream.")
    if len(matches) > 1:
        raise ValueError("More than one stream uses this address and port. Choose the configured camera by name.")
    return matches[0]


# Routes
@app.route('/')
def index():
    if app.config["DESKTOP_MODE"]:
        if current_user.is_authenticated:
            return redirect(url_for("dash_page"))
        return redirect(url_for("register" if registration_open() else "login"))
    return render_template('index.html')

@app.route('/login_page')
def login_page():
    return render_template("login.html")

@app.route('/register_page')
def register_page():
    return redirect(url_for("register"))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter(db.func.lower(User.email) == email).first() if email else None
        if user and len(password) <= 256 and check_password_hash(user.password, password):
            session.clear()
            login_user(user)
            session["dashboard_intro_id"] = secrets.token_urlsafe(12)
            return redirect(url_for("dash_page"))
        flash("Invalid email or password.", "error")
        return redirect(url_for("login"))

    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    with desktop_registration_lock if app.config["DESKTOP_MODE"] else nullcontext():
        return register_account()


def register_account():
    if not registration_open():
        flash("Registration is closed. Contact your workspace administrator.")
        return redirect(url_for("login"))
    if request.method == 'POST':
        username = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not (1 <= len(username) <= 100 and 3 <= len(email) <= 100 and "@" in email
                and 8 <= len(password) <= 256):
            flash("Enter a name, a valid email, and a password with at least 8 characters.", "error")
            return redirect(url_for("register"))

        existing_user = User.query.filter((User.username == username) | (db.func.lower(User.email) == email)).first()
        if existing_user:
            flash('Username or email already exists.')
            return redirect(url_for("register"))

        db.session.add(User(username=username, email=email, password=generate_password_hash(password)))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("Username or email already exists.", "error")
            return redirect(url_for("register"))

        flash('User registered successfully! Please log in.')
        return redirect(url_for("login"))

    return render_template('register.html')

@app.route('/upload')
@login_required
def upload():
    return render_template("VideoUpload.html", result=session.get("video_result"))

@app.route('/upload_file', methods=['POST'])
@login_required
def upload_file():
    from models.motion_amp import amp

    video = request.files.get("file")
    if not video or Path(video.filename).suffix.lower() != ".mp4":
        flash("Choose an MP4 video.", "error")
        return redirect(url_for("upload"))

    folder = Path(app.config["UPLOAD_FOLDER"]) / str(current_user.id)
    folder.mkdir(parents=True, exist_ok=True)
    result_id = uuid4()
    try:
        with tempfile.TemporaryDirectory(dir=folder) as work:
            source = Path(work) / "source.mp4"
            output = Path(work) / "amplified.avi"
            video.save(source)
            amp(str(source), str(output), alpha=2.5, beta=0.5, m=3)
            output.replace(folder / f"{result_id}.avi")
    except (ValueError, OSError):
        app.logger.warning("Motion amplification failed", exc_info=True)
        flash("This video could not be processed. Choose a playable MP4.", "error")
    else:
        previous = session.get("video_result")
        session["video_result"] = str(result_id)
        if previous:
            (folder / f"{UUID(previous)}.avi").unlink(missing_ok=True)
        flash("Your amplified video is ready to download.", "success")
    return redirect(url_for("upload"))


@app.route("/videos/<uuid:result_id>")
@login_required
def download_video(result_id):
    output = Path(app.config["UPLOAD_FOLDER"]) / str(current_user.id) / f"{result_id}.avi"
    if not output.is_file():
        abort(404)
    return send_file(output, as_attachment=True, download_name="indshield-amplified.avi", max_age=0)


@app.route('/<int:id>/submit_complaint_submited', methods=['POST'])
def submit_complaint_submited(id):
    if app.config["DESKTOP_MODE"] and current_user.get_id() != str(id):
        abort(404)
    db.get_or_404(User, id)
    full_name = request.form.get("fullName", "").strip()
    email = request.form.get("email", "").strip()
    alert_type = request.form.get("alertType", "")
    description = request.form.get("description", "").strip()
    attachment = request.files.get("file")
    attachment_limit = 5 * 1024 * 1024
    file_data = attachment.read(attachment_limit + 1) if attachment else None
    if (not 1 <= len(full_name) <= 100 or not 3 <= len(email) <= 100 or "@" not in email
            or not 1 <= len(description) <= 5000
            or alert_type not in {"Report an Alert", "Normal complaint", "Harassment reporting"}):
        flash("Fill in your name, email, category, and description.", "error")
    elif file_data and len(file_data) > attachment_limit:
        flash("Attachments must be 5 MB or smaller.", "error")
    else:
        db.session.add(complaint(full_name=full_name, email=email, alert_type=alert_type,
                                 description=description, file_data=file_data, user_id=id))
        db.session.commit()
        flash("Your complaint has been recorded.", "success")
    return redirect(url_for("complaint_form", id=id))

@app.route('/fire-detected', methods=['POST'])
@login_required
def fire_detected():
    db.session.add(Alert(user_id=current_user.id, date_time=datetime.now(), alert_type="Manual fire report"))
    db.session.commit()
    return jsonify(message="Fire report saved."), 201

def send_alert_message():
    settings = [integration_settings.get(name) for name in (
        "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER", "ADMIN_PHONE_NUMBER",
    )]
    if not all(settings):
        return
    from twilio.http.http_client import TwilioHttpClient
    from twilio.rest import Client

    account_sid, auth_token, sender, recipient = settings
    try:
        Client(account_sid, auth_token, http_client=TwilioHttpClient(timeout=5)).messages.create(
            body="Fire detected! Please take immediate action.",
            from_=sender,
            to=recipient,
        )
    except Exception:
        app.logger.warning("Fire SMS delivery failed.")

@app.route('/dashboard')
@login_required
def dash_page():
    cameras = Camera.query.filter_by(user_id=current_user.id).order_by(Camera.id).all()
    active_checks = sum(bool(flag) for camera in cameras for flag in (
        camera.fire_detection, camera.pose_alert, camera.restricted_zone, camera.safety_gear_detection,
    ))
    alerts = Alert.query.filter_by(user_id=current_user.id)
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return render_template("dash.html", cameras=cameras, active_checks=active_checks,
                           recent_alerts=alerts.filter(Alert.date_time.is_not(None)).order_by(Alert.date_time.desc()).limit(5).all(),
                           incidents_today=alerts.filter(Alert.date_time >= today).count(),
                           report_count=complaint.query.filter_by(user_id=current_user.id).count())

@app.route('/manage_camera')
@login_required
def manage_cam_page():
    if app.config["DESKTOP_MODE"]:
        return redirect(url_for("desktop_camera", edit=request.args.get("edit", type=int)))
    return render_camera_settings(editing_id=request.args.get("edit", type=int))


@app.route("/desktop/camera", methods=["GET", "POST"])
@login_required
def desktop_camera():
    if not app.config["DESKTOP_MODE"]:
        abort(404)
    owned = Camera.query.filter_by(user_id=current_user.id)
    cameras = owned.order_by(Camera.id).all()
    editing_id = request.args.get("edit", type=int)
    camera = owned.filter_by(id=editing_id).first_or_404() if editing_id is not None else None
    saved_source = source_for_camera(camera) if camera else None
    value = str(saved_source) if saved_source is not None else ""
    checked = {
        "fire": bool(camera and camera.fire_detection),
        "gear": bool(camera and camera.safety_gear_detection),
        "zone": bool(camera and camera.restricted_zone),
        "pose": bool(camera and camera.pose_alert),
    }
    resolution = error = None
    using_ip = request.method == "POST" and request.form.get("source_kind") == "ip"
    host = request.form.get("source_ip", "").strip()[:16] if using_ip else ""
    port = request.form.get("source_port", "").strip()[:6] if using_ip else ""
    if request.method == "POST":
        from models.desktop_camera import parse_source, read_preview

        value = request.form.get("source", "").strip()[:2049]
        checked = {name: name in request.form for name in checked}
        action = request.form.get("action")
        try:
            if using_ip:
                value = f"{IPv4Address(host)}:{port or '8080'}"
            source = parse_source(value)
            if action == "test" or source != saved_source:
                resolution = read_preview(source)
                if not resolution:
                    error = "No video frame received. Check that the camera is on and reachable, then try again."
        except ValueError as failure:
            error = str(failure)
        if not error and action == "save":
            with desktop_camera_lock:
                saved_cameras = owned.all()
                if any(other.id != editing_id and source_for_camera(other) == source for other in saved_cameras):
                    error = "This camera is already saved. Use Edit to change its settings."
                else:
                    save_desktop_camera(camera, source, checked)
                    flash("Camera saved.", "success")
                    return redirect(url_for("dash_page") if not cameras else url_for("desktop_camera"))
    sources = (source_for_camera(saved_camera) for saved_camera in cameras)
    saved_ips = sorted({address for source in sources
                        if isinstance(source, str) and (address := urlsplit(source).hostname)})
    return render_template("desktop_camera.html", value=value, checked=checked, resolution=resolution,
                           error=error, editing=camera, cameras=cameras, using_ip=using_ip,
                           ip=host, port=port, saved_ips=saved_ips), 422 if error else 200


def save_desktop_camera(camera, source, checked):
    if camera is None:
        camera = Camera(user_id=current_user.id)
        db.session.add(camera)
        db.session.flush()
    existing_id = camera.Cam_id
    stream = db.session.get(DesktopCameraStream, camera.id)
    if existing_id == DESKTOP_NETWORK_CAMERA:
        legacy_source = db.session.get(DesktopCameraSource, camera.user_id)
        if legacy_source is not None:
            db.session.delete(legacy_source)
    if isinstance(source, str):
        if not existing_id or existing_id.isdecimal():
            camera.Cam_id = f"Network camera {camera.id}"
        if stream is None:
            stream = DesktopCameraStream(camera_id=camera.id)
            db.session.add(stream)
        stream.url = source
    else:
        camera.Cam_id = str(source)
        if stream is not None:
            db.session.delete(stream)
    camera.fire_detection = checked["fire"]
    camera.safety_gear_detection = checked["gear"]
    camera.restricted_zone = checked["zone"]
    camera.pose_alert = checked["pose"]
    db.session.commit()


def render_camera_settings(editing_id=None, draft=None, source_error=None):
    cameras = Camera.query.filter_by(user_id=current_user.id).order_by(Camera.id).all()
    editing = next((camera for camera in cameras if camera.id == editing_id), None)
    if editing_id is not None and editing is None:
        abort(404)
    return render_template("manage_cam.html", cameras=cameras, editing=editing,
                           configured_names=sorted(app.config["CAMERA_SOURCES"]),
                           network_choices=network_camera_choices(), draft=draft or {},
                           source_error=source_error)

@app.route('/get_cam_details', methods=['POST'])
@login_required
def getting_cam_details():
    if app.config["DESKTOP_MODE"]:
        abort(404)
    camid = request.form.get("Cam_id", "").strip()
    fire_bool = "fire" in request.form
    pose_bool = "pose_alert" in request.form
    r_bool = "R_zone" in request.form
    s_gear_bool = "Safety_gear" in request.form

    use_ip_fields = request.form.get("source_kind") == "ip"
    if use_ip_fields or (":" in camid and camera_source(camid) is None):
        if use_ip_fields:
            address = request.form.get("source_ip", "").strip()
            port = request.form.get("source_port", "").strip()
        else:
            address, port = (part.strip() for part in camid.rsplit(":", 1))
        try:
            camid = resolve_camera_address(address, port, network_camera_choices())
        except ValueError as error:
            draft = {"ip": address[:15], "port": port[:5], "kind": "ip",
                     "fire": fire_bool, "pose": pose_bool, "zone": r_bool, "gear": s_gear_bool}
            return render_camera_settings(draft=draft, source_error=str(error)), 422
    if not camid or len(camid) > 100 or camera_source(camid) is None:
        flash("Enter a local camera index (0–99) or a configured camera name.", "error")
        return redirect(url_for("manage_cam_page"))

    try:
        camera = Camera.query.filter_by(Cam_id=camid, user_id=current_user.id).first()
        if camera:
            camera.fire_detection = fire_bool
            camera.pose_alert = pose_bool
            camera.restricted_zone = r_bool
            camera.safety_gear_detection = s_gear_bool
        else:
            camera = Camera(user_id=current_user.id, Cam_id=camid, fire_detection=fire_bool,
                            pose_alert=pose_bool, restricted_zone=r_bool, safety_gear_detection=s_gear_bool)
        db.session.add(camera)
        db.session.commit()
        flash("Camera settings saved.", "success")
    except Exception as e:
        db.session.rollback()
        logging.error(f"Error updating camera details for user ID {current_user.id}: {str(e)}")
        flash("Camera settings could not be saved.", "error")
    return redirect("/manage_camera")

@app.route('/notifications')
@login_required
def notifications():
    try:
        alerts = Alert.query.filter_by(user_id=current_user.id).order_by(Alert.date_time.desc()).all()
        snapshots = {alert.id: base64.b64encode(alert.frame_snapshot).decode("ascii")
                     for alert in alerts if alert.frame_snapshot}
        logging.info(f"Notifications accessed by user {current_user.username}.")
        return render_template('notifications.html', alerts=alerts, snapshots=snapshots)
    except Exception as e:
        logging.error(f"Error loading notifications: {str(e)}")
        flash("Error loading notifications.")
        return redirect('/dashboard')


@app.route('/complaints')
@login_required
def complaint_page():
    complaints = complaint.query.filter_by(user_id=current_user.id).order_by(complaint.id.desc()).all()
    return render_template('complaints.html', complaints=complaints, user=current_user)


@app.route('/complaint/<int:id>')
def complaint_form(id):
    if app.config["DESKTOP_MODE"] and current_user.get_id() != str(id):
        abort(404)
    user = db.get_or_404(User, id)
    return render_template("complaint_form.html", username=user.username, id=user.id)


@app.route("/complaints/<int:id>/attachment")
@login_required
def complaint_attachment(id):
    entry = complaint.query.filter_by(id=id, user_id=current_user.id).first_or_404()
    if not entry.file_data:
        abort(404)
    return send_file(BytesIO(entry.file_data), mimetype="application/octet-stream", as_attachment=True,
                     download_name=f"complaint-{id}-attachment", max_age=0)


def delete_owned(model, item_id, return_endpoint, message):
    item = model.query.filter_by(id=item_id, user_id=current_user.id).first_or_404()
    db.session.delete(item)
    db.session.commit()
    flash(message, "success")
    return redirect(url_for(return_endpoint))


@app.route('/delete/<int:id>', methods=['POST'])
@login_required
def delete(id):
    return delete_owned(complaint, id, "complaint_page", "Complaint deleted.")


@app.route('/delete_notification/<int:id>', methods=['POST'])
@login_required
def delete_notification(id):
    return delete_owned(Alert, id, "notifications", "Notification deleted.")


@app.route('/delete_camera/<int:id>', methods=['POST'])
@login_required
def delete_camera(id):
    if app.config["DESKTOP_MODE"]:
        camera = Camera.query.filter_by(id=id, user_id=current_user.id).first_or_404()
        stream = db.session.get(DesktopCameraStream, camera.id)
        if stream is not None:
            db.session.delete(stream)
        if camera.Cam_id == DESKTOP_NETWORK_CAMERA:
            legacy_source = db.session.get(DesktopCameraSource, camera.user_id)
            if legacy_source is not None:
                db.session.delete(legacy_source)
    return delete_owned(Camera, id, "manage_cam_page", "Camera deleted.")

def weekly_incidents(user_id):
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=6)
    day = db.func.date(Alert.date_time)
    rows = db.session.execute(
        db.select(day, Alert.alert_type, db.func.count(Alert.id))
        .where(Alert.user_id == user_id, Alert.date_time >= start, Alert.date_time < today + timedelta(days=1))
        .group_by(day, Alert.alert_type)
        .order_by(day, Alert.alert_type)
    )
    return start, [(str(date), kind or "Unclassified", count) for date, kind, count in rows]


@app.route("/analytics")
@login_required
def analytics():
    start, rows = weekly_incidents(current_user.id)
    daily = Counter()
    categories = Counter()
    for day, label, count in rows:
        daily[day] += count
        categories[label] += count
    peak = max(daily.values(), default=1)
    days = []
    for index in range(7):
        date = start + timedelta(days=index)
        count = daily[date.date().isoformat()]
        days.append({"label": date.strftime("%a %d"), "count": count, "height": round(count * 100 / peak)})
    return render_template("analytics.html", days=days, categories=categories.most_common(), total=sum(daily.values()))


@app.route("/analytics/export.csv")
@login_required
def download_analytics():
    _, rows = weekly_incidents(current_user.id)
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(("date", "incident_type", "count"))
    for day, kind, count in rows:
        if kind.startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
            kind = "'" + kind
        writer.writerow((day, kind, count))
    return Response(output.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": "attachment; filename=indshield-incidents.csv",
        "Cache-Control": "private, no-store",
    })


@app.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    session.pop("_csrf", None)
    session.pop("video_result", None)
    session.pop("dashboard_intro_id", None)
    return redirect(url_for("index"))

@app.route('/video_feed/<string:Cam_id>')
@login_required
def video_feed(Cam_id):
    camera = Camera.query.filter_by(Cam_id=Cam_id, user_id=current_user.id).first_or_404()
    source = source_for_camera(camera)
    if source is None:
        abort(404)
    from models.camera_monitor import open_capture

    capture = open_capture(source)
    if not capture.isOpened():
        capture.release()
        abort(503, description="The camera is unavailable.")

    switches = {"people": camera.restricted_zone, "pose": camera.pose_alert,
                "fire": camera.fire_detection, "gear": camera.safety_gear_detection}
    enabled = [kind for kind, active in switches.items() if active]
    response = Response(process_frames(capture, Cam_id, enabled, current_user.id),
                        mimetype="multipart/x-mixed-replace; boundary=frame",
                        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    response.call_on_close(capture.release)
    return response


@app.route("/chatbot")
@login_required
def chatbot():
    return render_template("chatbot.html", connected=bool(gemini_key()))


def gemini_key():
    key = app.config["GEMINI_API_KEY"].strip()
    return "" if key == "your_google_gemini_key" else key


@app.route("/chatbot/api", methods=["POST"])
@login_required
def chatbot_api():
    request.max_content_length = 24 * 1024
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("message"), str):
        return jsonify(error="Enter a question."), 400
    message = data["message"].strip()
    if not 1 <= len(message) <= 1200:
        return jsonify(error="Enter a question up to 1,200 characters."), 400
    if not assistant_limiter.allow(current_user.id):
        return jsonify(error="Wait a moment before sending another question."), 429

    key = gemini_key()
    desktop = app.config["DESKTOP_MODE"]
    if key:
        history = []
        entries = data.get("history")
        if isinstance(entries, list):
            for item in entries[-8:]:
                if (isinstance(item, dict) and item.get("role") in ("user", "model")
                        and isinstance(item.get("text"), str) and item["text"].strip()):
                    history.append({"role": item["role"], "parts": [{"text": item["text"][:1200]}]})
        try:
            answer = gemini_answer(key, app.config["GEMINI_MODEL"], message, history, desktop=desktop)
            if answer:
                return jsonify(response=answer, source="gemini")
        except (requests.RequestException, ValueError, TypeError, AttributeError):
            app.logger.warning("Gemini is unavailable. Serving local help.")
    return jsonify(response=local_answer(message, desktop=desktop), source="local")


def recognition_ready():
    return all(checkpoint.destination.is_file() for checkpoint in FACE_CHECKPOINTS)


@app.route('/upload_employee', methods=['GET', 'POST'])
@login_required
def upload_employee_route():
    ready = recognition_ready()
    if request.method == "GET":
        return render_template("upload_employee.html", ready=ready)
    if not ready:
        abort(503, description="Install the employee recognition checkpoints first.")

    name = request.form.get("name", "").strip()
    department = request.form.get("department", "").strip()
    portrait = request.files.get("image")
    if not 1 <= len(name) <= 100 or len(department) > 100 or not portrait or request.form.get("consent") != "on":
        flash("Enter a name and portrait, and confirm permission.", "error")
        return redirect(url_for("upload_employee_route"))
    limit = 5 * 1024 * 1024
    image = portrait.read(limit + 1)
    if len(image) > limit:
        flash("Portraits must be 5 MB or smaller.", "error")
        return redirect(url_for("upload_employee_route"))

    from models.face_auth import FaceEngine

    try:
        embedding = FaceEngine().enroll(image)
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("upload_employee_route"))
    except Exception:
        app.logger.exception("Employee enrollment failed.")
        flash("Employee recognition is currently unavailable.", "error")
        return redirect(url_for("upload_employee_route"))

    db.session.add(Employee(user_id=current_user.id, name=name, department=department, embedding=embedding))
    db.session.commit()
    flash("Employee enrolled.", "success")
    return redirect(url_for("manage_employees_route"))


@app.route('/live_recognition')
@login_required
def live_recognition_route():
    camera_id = request.args.get("camera", type=int)
    if camera_id is None:
        return redirect(url_for("face_auth_page"))
    camera = Camera.query.filter_by(id=camera_id, user_id=current_user.id).first_or_404()
    source = source_for_camera(camera)
    if source is None or not recognition_ready():
        abort(503, description="The recognition feed is unavailable.")
    known = db.session.execute(db.select(Employee.name, Employee.embedding)
                               .where(Employee.user_id == current_user.id)).all()
    if not known:
        abort(409, description="Enroll an employee before starting live recognition.")

    from models.camera_monitor import open_capture
    from models.face_auth import FaceEngine, recognition_frames

    try:
        engine = FaceEngine()
    except Exception:
        app.logger.exception("Employee recognition could not start.")
        abort(503, description="The recognition model could not load.")
    capture = open_capture(source)
    if not capture.isOpened():
        capture.release()
        abort(503, description="The camera is unavailable.")
    response = Response(recognition_frames(capture, known, engine),
                        mimetype="multipart/x-mixed-replace; boundary=frame",
                        headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
    response.call_on_close(capture.release)
    return response


@app.route('/manage_employees')
@login_required
def manage_employees_route():
    employees = Employee.query.filter_by(user_id=current_user.id).order_by(Employee.name).all()
    return render_template("manage_employees.html", employees=employees)


@app.route('/employees/<int:id>/delete', methods=['POST'])
@login_required
def delete_employee(id):
    return delete_owned(Employee, id, "manage_employees_route", "Employee enrollment removed.")


@app.route('/face_auth')
@login_required
def face_auth_page():
    cameras = Camera.query.filter_by(user_id=current_user.id).order_by(Camera.id).all()
    count = Employee.query.filter_by(user_id=current_user.id).count()
    return render_template("face_auth.html", ready=recognition_ready(), employee_count=count, cameras=cameras)


@app.route('/about')
def about():
    return render_template('about.html')


def persist_incident(user_id, camera_key, alert_type, snapshot):
    now = datetime.now()
    key = (user_id, camera_key, alert_type)
    with app.app_context():
        claim = db.session.execute(update(IncidentCooldown).where(
            IncidentCooldown.user_id == user_id,
            IncidentCooldown.camera_key == camera_key,
            IncidentCooldown.alert_type == alert_type,
            IncidentCooldown.last_seen <= now - timedelta(minutes=1),
        ).values(last_seen=now))
        if not claim.rowcount:
            if db.session.get(IncidentCooldown, key) is not None:
                return False
            db.session.add(IncidentCooldown(user_id=user_id, camera_key=camera_key,
                                            alert_type=alert_type, last_seen=now))
        db.session.add(Alert(user_id=user_id, date_time=now, alert_type=alert_type, frame_snapshot=snapshot))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if db.session.get(IncidentCooldown, key) is not None:
                return False
            raise
    return True


def process_frames(capture, camera_key, enabled, user_id):
    import cv2

    from models.camera_monitor import CameraMonitor, mjpeg

    try:
        monitor = CameraMonitor(camera_key, enabled)
        while True:
            readable, frame = capture.read()
            if not readable:
                return
            height, width = frame.shape[:2]
            if width > 1280:
                frame = cv2.resize(frame, (1280, max(1, round(height * 1280 / width))))
            output, incidents = monitor.process(frame)
            encoded, buffer = cv2.imencode(".jpg", output)
            if not encoded:
                continue
            snapshot = buffer.tobytes()
            for alert_type in incidents:
                try:
                    saved = persist_incident(user_id, camera_key, alert_type, snapshot)
                except Exception:
                    app.logger.exception("Could not save a camera incident")
                    continue
                if saved and alert_type == "Fire detected":
                    sms_worker.submit(send_alert_message)
            yield mjpeg(snapshot)
    finally:
        capture.release()


if __name__ == "__main__":
    with app.app_context():
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)
        db.create_all()
    app.run()
