import os
import base64
import json
import secrets
import tempfile
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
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
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))
logging.basicConfig(level=logging.INFO)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32),
    SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL", "sqlite:///user.db"),
    UPLOAD_FOLDER=Path(app.instance_path) / "videos",
    MAX_CONTENT_LENGTH=100 * 1024 * 1024,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE") == "1",
    CAMERA_SOURCES=json.loads(os.getenv("INDSHIELD_CAMERA_SOURCES", "{}")),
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
    if request.method != "POST" or request.endpoint in {
        "chatbot_api", "test_gemini_api", "chat_with_gemini", "debug_gemini",
    }:
        return
    expected = session.get("_csrf")
    submitted = request.headers.get("X-CSRF-Token") or request.form.get("_csrf", "")
    if not expected or not secrets.compare_digest(expected.encode(), submitted.encode()):
        abort(400, description="Refresh the page and submit the form again.")


@app.errorhandler(413)
def upload_too_large(_error):
    return "File exceeds the 100 MB request limit.", 413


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


sms_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fire-sms")


def camera_source(camera_id):
    if camera_id.isascii() and camera_id.isdecimal() and len(camera_id) <= 2:
        return int(camera_id)
    return app.config["CAMERA_SOURCES"].get(camera_id)

# Routes
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/login_page')
def login_page():
    return render_template("login.html")

@app.route('/register_page')
def register_page():
    return render_template("register.html")

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter(db.func.lower(User.email) == email).first() if email else None
        if user and len(password) <= 256 and check_password_hash(user.password, password):
            session.clear()
            login_user(user)
            return redirect(url_for("dash_page"))
        flash("Invalid email or password.", "error")
        return redirect(url_for("login"))

    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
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
    settings = [os.getenv(name) for name in (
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
    cameras = Camera.query.filter_by(user_id=current_user.id).order_by(Camera.id).all()
    editing_id = request.args.get("edit", type=int)
    editing = next((camera for camera in cameras if camera.id == editing_id), None)
    if editing_id is not None and editing is None:
        abort(404)
    return render_template("manage_cam.html", cameras=cameras, editing=editing)

@app.route('/get_cam_details', methods=['POST'])
@login_required
def getting_cam_details():
    camid = request.form.get("Cam_id", "").strip()
    if not camid or len(camid) > 100 or camera_source(camid) is None:
        flash("Enter a local camera index (0–99) or a configured camera name.", "error")
        return redirect(url_for("manage_cam_page"))
    fire_bool = "fire" in request.form
    pose_bool = "pose_alert" in request.form
    r_bool = "R_zone" in request.form
    s_gear_bool = "Safety_gear" in request.form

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
    user = db.get_or_404(User, id)
    return render_template("complaint_form.html", username=user.username, id=user.id)


@app.route("/complaints/<int:id>/attachment")
@login_required
def complaint_attachment(id):
    from io import BytesIO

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
    return delete_owned(Camera, id, "manage_cam_page", "Camera deleted.")

@app.route('/analytics')
def analytics():
    return render_template('analytics.html')

@app.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    session.pop("_csrf", None)
    session.pop("video_result", None)
    return redirect(url_for("index"))

@app.route('/video_feed/<string:Cam_id>')
@login_required
def video_feed(Cam_id):
    camera = Camera.query.filter_by(Cam_id=Cam_id, user_id=current_user.id).first_or_404()
    source = camera_source(Cam_id)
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


#-----------CHATBOT-----------------
API_KEY = os.getenv("GEMINI_API_KEY")

@app.route('/chatbot')
def chatbot():
    return render_template('chatbot.html') 

@app.route('/chatbot/api', methods=['POST'])
def chatbot_api():
    """Handle chatbot API requests with proper error handling for quota issues"""
    try:
        data = request.get_json()
        user_message = data.get('message', '')
        
        if not user_message:
            return jsonify({'error': 'No message provided'}), 400
            
        if not API_KEY or API_KEY == 'your_google_gemini_key':
            return jsonify({
                'error': 'Gemini API key not configured. Please set up your API key in the .env file.',
                'fallback_response': 'I am IndShield AI assistant. I can help you with:\n- Understanding the safety monitoring features\n- Explaining motion detection and fire safety\n- Providing information about restricted zones\n- Assistance with face recognition systems\n\nHowever, the AI functionality requires a valid Gemini API key to be configured.'
            }), 200
            
        # Import and use Gemini API
        import google.generativeai as genai
        genai.configure(api_key=API_KEY)
        model = genai.GenerativeModel('gemini-1.5-flash')
        
        # Create context about IndShield
        context = """
        You are an AI assistant for IndShield, an industrial safety monitoring web application. 
        IndShield features include:
        - Motion Amplification: Detecting subtle equipment movements for predictive maintenance
        - Emergency Alert System: Hand gesture detection (L pose) for emergency alerts
        - Restricted Zone Enforcement: Monitoring unauthorized access to restricted areas
        - Fire and Safety Gear Detection: Real-time detection of safety equipment and fire hazards
        
        Answer questions about these features, industrial safety, and how to use the application.
        """
        
        prompt = f"{context}\n\nUser question: {user_message}"
        response = model.generate_content(prompt)
        
        return jsonify({'response': response.text})
        
    except Exception as e:
        error_msg = str(e)
        
        # Handle specific quota errors
        if "quota" in error_msg.lower() or "429" in error_msg:
            return jsonify({
                'error': 'API quota exceeded. Please try again later or check your Gemini API billing.',
                'fallback_response': f'I am IndShield AI assistant. Due to API limitations, I cannot provide AI responses right now. However, I can tell you that IndShield helps with:\n\n• Motion Detection for equipment monitoring\n• Emergency alerts through gesture recognition\n• Restricted zone access control\n• Fire and safety gear detection\n\nFor specific questions about the system, please refer to the documentation or contact support.'
            }), 200
        else:
            return jsonify({
                'error': f'An error occurred: {error_msg}',
                'fallback_response': 'I apologize, but I cannot process your request right now. IndShield is an industrial safety monitoring system with features for motion detection, emergency alerts, zone monitoring, and safety compliance.'
            }), 500

#----------------------
# Face authentication routes 
@app.route('/upload_employee', methods=['GET', 'POST'])
def upload_employee_route():
    return upload_employee()

@app.route('/live_recognition')
def live_recognition_route():
    return live_recognition()

@app.route('/manage_employees')
def manage_employees_route():
    return manage_employees()

@app.route('/face_auth')
def face_auth_page():
    return render_template('face_auth.html')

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


# Gemini API routes for chatbot functionality
def test_gemini_endpoints(api_key, test_message="Hello", max_tokens=2048):
    """Test different Gemini API endpoints to find the working one"""
    endpoints = [
        'https://generativelanguage.googleapis.com/v1/models/gemini-pro:generateContent',
        'https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent',
        'https://generativelanguage.googleapis.com/v1/models/gemini-1.5-flash:generateContent',
        'https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent'
    ]
    
    headers = {'Content-Type': 'application/json'}
    payload = {
        'contents': [{'parts': [{'text': test_message}]}],
        'generationConfig': {
            'temperature': 0.7,
            'topK': 40,
            'topP': 0.95,
            'maxOutputTokens': max_tokens
        }
    }
    
    for endpoint in endpoints:
        try:
            url = f"{endpoint}?key={api_key}"
            response = requests.post(url, headers=headers, json=payload, timeout=15)
            if response.status_code == 200:
                return endpoint, response
        except:
            continue
    
    return None, None

@app.route('/test_gemini_api', methods=['POST'])
def test_gemini_api():
    """Test Gemini API connection with endpoint discovery"""
    try:
        data = request.get_json()
        api_key = data.get('api_key')
        message = data.get('message', 'Hello, this is a connection test.')
        
        if not api_key:
            return jsonify({'success': False, 'error': 'API key is required'})
        
        # Try to find a working endpoint
        working_endpoint, response = test_gemini_endpoints(api_key, message)
        
        if working_endpoint and response:
            data = response.json()
            if 'candidates' in data and len(data['candidates']) > 0:
                # Store the working endpoint in session or return it
                return jsonify({
                    'success': True, 
                    'message': 'API connection successful',
                    'endpoint': working_endpoint
                })
            else:
                return jsonify({'success': False, 'error': 'API returned empty response'})
        else:
            return jsonify({
                'success': False, 
                'error': 'Unable to connect to any Gemini API endpoint. This could mean:\n1. Gemini API is not available in your region\n2. Your API key is invalid or expired\n3. API quotas are exceeded\n4. Network connectivity issues\n\nPlease try:\n- Regenerating your API key\n- Using a VPN if in an unsupported region\n- Checking Google Cloud Console for API status'
            })
            
    except requests.exceptions.Timeout:
        return jsonify({'success': False, 'error': 'Request timed out. Please check your internet connection.'})
    except requests.exceptions.ConnectionError:
        return jsonify({'success': False, 'error': 'Unable to connect to Gemini API. Please check your internet connection.'})
    except Exception as e:
        logging.error(f"Gemini API test error: {e}")
        return jsonify({'success': False, 'error': f'Connection failed: {str(e)}'})

@app.route('/chat_with_gemini', methods=['POST'])
def chat_with_gemini():
    """Handle chat requests with Gemini API"""
    try:
        data = request.get_json()
        api_key = data.get('api_key')
        user_message = data.get('message')
        conversation_history = data.get('conversation_history', [])
        
        if not api_key or not user_message:
            return jsonify({'success': False, 'error': 'API key and message are required'})
        
        # System prompt with IndShield information
        system_prompt = """You are the IndShield AI Assistant, an expert on industrial safety and the IndShield web application. IndShield is a cutting-edge web application designed to revolutionize industrial safety protocols using advanced technologies.

Key Features of IndShield:
- Motion Amplification: Identifies subtle equipment movements invisible to the naked eye for proactive maintenance
- Emergency Alert System: Detects specific gestures (L pose) for emergency assistance
- Restricted Zone Enforcement: Uses CCTV feeds and object detection to monitor unauthorized access
- Fire and Safety Gear Detection: Employs machine learning to identify safety gear and fire risks in real-time
- Live Recognition: Real-time employee face recognition for access control and safety monitoring

Technologies Used:
- Backend: Flask (Python web framework)
- Database: SQLAlchemy ORM with SQLite
- Machine Learning: YOLOv8 for object detection
- Computer Vision: OpenCV for image/video processing
- Face Recognition: Custom OpenCV-based face detection system
- Frontend: Bootstrap 5, modern CSS with glass morphism design

Benefits:
- Early detection of potential issues to minimize downtime
- Enhanced maintenance and equipment optimization
- Reduced risk of accidents through safety protocol enforcement  
- Improved emergency response times

You should provide helpful, accurate information about IndShield's features, troubleshooting, setup instructions, and industrial safety best practices. Always maintain a professional and helpful tone."""
        
        # Build a more structured message for better responses
        context_message = f"""You are the IndShield AI Assistant, an expert on industrial safety and the IndShield web application. 

IndShield is a cutting-edge web application designed to revolutionize industrial safety protocols using advanced technologies.

Key Features of IndShield:
- Motion Amplification: Identifies subtle equipment movements invisible to the naked eye for proactive maintenance
- Emergency Alert System: Detects specific gestures (L pose) for emergency assistance  
- Restricted Zone Enforcement: Uses CCTV feeds and object detection to monitor unauthorized access
- Fire and Safety Gear Detection: Employs machine learning to identify safety gear and fire risks in real-time
- Live Recognition: Real-time employee face recognition for access control and safety monitoring

Technologies Used:
- Backend: Flask (Python web framework)
- Database: SQLAlchemy ORM with SQLite
- Machine Learning: YOLOv8 for object detection
- Computer Vision: OpenCV for image/video processing
- Face Recognition: Custom OpenCV-based face detection system
- Frontend: Bootstrap 5, modern CSS with glass morphism design

Please provide helpful, accurate information about IndShield's features, troubleshooting, setup instructions, and industrial safety best practices. Always maintain a professional and helpful tone.

User question: {user_message}

Please provide a complete and detailed response:"""
        
        # Try to find a working endpoint for the chat with higher token limit
        working_endpoint, response = test_gemini_endpoints(api_key, context_message, max_tokens=2048)
        
        if working_endpoint and response and response.status_code == 200:
            result = response.json()
            if 'candidates' in result and len(result['candidates']) > 0:
                bot_response = result['candidates'][0]['content']['parts'][0]['text']
                return jsonify({
                    'success': True, 
                    'response': bot_response
                })
            else:
                return jsonify({'success': False, 'error': 'No response generated from API'})
        else:
            return jsonify({
                'success': False, 
                'error': 'Unable to connect to Gemini API. Please check your API key and internet connection.'
            })
            
    except requests.exceptions.Timeout:
        return jsonify({'success': False, 'error': 'Request timed out. Please try again.'})
    except requests.exceptions.ConnectionError:
        return jsonify({'success': False, 'error': 'Unable to connect to Gemini API. Please check your internet connection.'})
    except Exception as e:
        logging.error(f"Gemini API chat error: {e}")
        return jsonify({'success': False, 'error': f'Chat request failed: {str(e)}'})

@app.route('/debug_gemini', methods=['POST'])
def debug_gemini():
    """Debug route to test different Gemini API configurations"""
    try:
        data = request.get_json()
        api_key = data.get('api_key')
        
        if not api_key:
            return jsonify({'success': False, 'error': 'API key is required'})
        
        debug_info = []
        
        # Test different endpoints
        endpoints = [
            ('v1/gemini-pro', 'https://generativelanguage.googleapis.com/v1/models/gemini-pro:generateContent'),
            ('v1beta/gemini-pro', 'https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent'),
            ('v1/gemini-1.5-flash', 'https://generativelanguage.googleapis.com/v1/models/gemini-1.5-flash:generateContent'),
            ('v1beta/gemini-1.5-flash', 'https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent')
        ]
        
        headers = {'Content-Type': 'application/json'}
        payload = {
            'contents': [{'parts': [{'text': 'Hello, this is a test.'}]}],
            'generationConfig': {'temperature': 0.7, 'maxOutputTokens': 100}
        }
        
        for name, endpoint in endpoints:
            try:
                url = f"{endpoint}?key={api_key}"
                response = requests.post(url, headers=headers, json=payload, timeout=10)
                debug_info.append({
                    'endpoint': name,
                    'status_code': response.status_code,
                    'success': response.status_code == 200,
                    'error': response.text if response.status_code != 200 else None
                })
            except Exception as e:
                debug_info.append({
                    'endpoint': name,
                    'status_code': None,
                    'success': False,
                    'error': str(e)
                })
        
        return jsonify({
            'success': True,
            'debug_info': debug_info,
            'api_key_prefix': api_key[:10] + '...' if len(api_key) > 10 else api_key
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Debug failed: {str(e)}'})

if __name__ == "__main__":
    with app.app_context():
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)
        db.create_all()
    app.run()
