import eventlet
eventlet.monkey_patch()

from flask import Flask, request, render_template, redirect, url_for, session,jsonify,json
from flask_socketio import SocketIO, emit,join_room
import pymysql
import os
from dotenv import load_dotenv
from datetime import datetime, date
import traceback
import uuid
import re

app = Flask(__name__)
load_dotenv()
socketio = SocketIO(app)

app.secret_key = os.getenv('SECRET_KEY', 'default_dev_key')
PORT = int(os.getenv('PORT', 5000))

import google.generativeai as genai

# Configure your API key
genai.configure(api_key="AIzaSyCiu1Obb2OCP9jROl1_zT9X7nyp5tvVkhg")

def generate_gemini_reply(prompt):
    try:
        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        return response.text
    except Exception as e:
        print("Gemini Error:", str(e))
        return "🤖 Sorry, I couldn't fetch a response from Gemini right now."


# ───── Database Connection ─────
def get_db_connection():
    return pymysql.connect(
        host='localhost',
        user='root',
        password='',
        database='college_db',
        port=3306
    )

# ───── Routes ─────

@app.route('/')
def homepage():
    return render_template('homepage.html')


from flask import request, jsonify, render_template, redirect, url_for, session

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        return render_template('homepage.html')

    email = request.form.get('email')
    password = request.form.get('password')
    role = request.form.get('role')

    conn = get_db_connection()
    cursor = conn.cursor()

    if role == 'admin':
        cursor.execute("SELECT * FROM admin WHERE email = %s AND password = %s", (email, password))
        admin = cursor.fetchone()
        cursor.close()
        conn.close()

        if admin:
            session['admin'] = email
            return jsonify({'redirect': url_for('dashboard')})
        else:
            return "❌ Invalid Admin Credentials", 401

    elif role == 'student':
        cursor.execute("SELECT id FROM student WHERE email = %s AND password = %s", (email, password))
        student = cursor.fetchone()
        cursor.close()
        conn.close()

        if student:
            session['student'] = email
            session['student_id'] = student[0]
            session['email'] = email
            return jsonify({'redirect': url_for('chatbot')})
        else:
            return "❌ Invalid Student Credentials", 401

    return "❌ Invalid Role", 400

    
@app.route('/view_escalation/<int:escalation_id>')
def view_escalation(escalation_id):
    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # Fetch actual student_id using escalation id
    cursor.execute("SELECT student_id, issue FROM live_escalations WHERE id = %s", (escalation_id,))
    row = cursor.fetchone()

    if not row:
        return "Invalid escalation ID", 404

    student_id = row['student_id']  # ✅ This is the correct student_id
    issue = row['issue']

    # Get past chat history
    cursor.execute("SELECT message, message_from, timestamp FROM student_admin_chat WHERE student_id = %s", (student_id,))

    chat_data = cursor.fetchall()

    return render_template('student_chat_admin.html', student_id=student_id, issue=issue, chat_data=chat_data,role="student")

@app.route('/view_escalation_data')
def view_escalation_data():
    if 'student_id' not in session:
        return jsonify([])

    student_id = session['student_id']
    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    cursor.execute("SELECT message, message_from FROM student_admin_chat WHERE student_id = %s", (student_id,))
    chat_data = cursor.fetchall()

    return jsonify([
        {
            "message": row["message"],
            "sender": row["message_from"]
        } for row in chat_data
    ])



@app.route('/view_escalation_messages/<int:student_id>')
def view_escalation_messages(student_id):
    conn = get_db_connection()
    cur = conn.cursor(pymysql.cursors.DictCursor)
    cur.execute("""
      SELECT message, message_from FROM student_admin_chat 
      WHERE student_id=%s ORDER BY timestamp
    """, (student_id,))
    msgs = cur.fetchall()
    cur.close(); conn.close()
    return jsonify(messages=msgs)

@app.route('/send_admin_chat', methods=['POST'])
def send_admin_chat():
    data = request.get_json()
    student_id = data['student_id']
    msg = data['message']
    msg_from = data['message_from']
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("""
      INSERT INTO student_admin_chat (student_id, admin_id, message_from, message, timestamp) 
      VALUES (%s, 1, %s, %s, NOW())
    """, (student_id, msg_from, msg))
    conn.commit()
    cur.close(); conn.close()
    return "OK", 200

@app.route('/register', methods=['POST'])
def register():
    name = request.form.get('name')
    contact = request.form.get('contact')
    dept_input = request.form.get('department', '').strip().lower()
    email = request.form.get('email')
    password = request.form.get('password')

    if not all([name, contact, dept_input, email, password]):
        return "❌ All fields are required.", 400

    # ✅ Department mapping (short → full name)
    dept_map = {
        'cse': 'Computer Science and Engineering',
        'ece': 'Electronics and Communication Engineering',
        'eee': 'Electrical and Electronics Engineering',
        'mech': 'Mechanical Engineering',
        'civil': 'Civil Engineering',
        'it': 'Information Technology',
        'bme': 'Biomedical Engineering',
        'chemical': 'Chemical Engineering'
    }

    department = dept_map.get(dept_input, dept_input.title())  # fallback to title case

    if not email.endswith("@college.com"):
        return "❌ Email must end with @college.com", 400

    if not re.match(r'^(?=.*[A-Z])(?=.*[@$!%*?&]).{6,}$', password):
        return "❌ Password must be 6+ chars with 1 capital & 1 special character.", 400

    if not re.match(r'^\d{10}$', contact):
        return "❌ Contact must be 10 digits.", 400

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # Get department_id from department table
        cursor.execute("SELECT dept_id FROM department WHERE LOWER(name) = %s", (department.lower(),))
        dept = cursor.fetchone()
        if not dept:
            return "❌ Invalid department.", 400
        department_id = dept[0]

        # Check if user already exists
        cursor.execute("SELECT id FROM student WHERE email = %s", (email,))
        if cursor.fetchone():
            return "⚠️ Account already exists with this email.", 400

        cursor.execute("""
            INSERT INTO student (name, contact, email, password, department_id)
            VALUES (%s, %s, %s, %s, %s)
        """, (name, contact, email, password, department_id))
        conn.commit()
        return "✅ Account created successfully!", 200

    except Exception as e:
        return f"❌ Registration failed: {e}", 500
    finally:
        cursor.close()
        conn.close()

@app.route('/chatbot')
def chatbot():
    if 'student' not in session:
        return redirect(url_for('login'))

    email = session['student']
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT s.id, s.name, s.contact, s.email, d.name 
        FROM student s
        JOIN department d ON s.department_id = d.dept_id
        WHERE s.email = %s
    """, (email,))

    result = cursor.fetchone()
    cursor.close()
    conn.close()

    if result:
        student_id, name, phone, email, department_name = result
        return render_template(
            'chatbot.html',
            student_id=student_id,
            student_email=email,
            student_name=name,
            student_phone=phone,
            student_dept=department_name
        )
    else:
        return "❌ Student not found.", 404

@app.route('/save_chat', methods=['POST'])
def save_chat():
    data = request.get_json()

    student_id = data.get('student_id')
    sender = data.get('message_from')
    message = data.get('message')

    if not student_id or not sender or not message:
        return "Missing required fields", 400
    print("🔍 Received message:", data)

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        # Get the student's email using student_id
        cursor.execute("SELECT email FROM student WHERE id = %s", (student_id,))
        result = cursor.fetchone()
        email = result[0] if result else None

        # Insert chat along with email
        cursor.execute(
            """
            INSERT INTO student_chatbot_chat (student_id, email, message_from, message, timestamp)
            VALUES (%s, %s, %s, %s, NOW())
            """,
            (student_id, email, sender, message)
        )
        conn.commit()
        return "Message saved", 200
    except Exception as e:
        print("❌ Error saving message:", e)
        return "Database error", 500
    finally:
        cursor.close()
        conn.close()


@app.route('/save_chat_session', methods=['POST'])
def save_chat_session():
    try:
        data = request.get_json()
        print("📦 Received session data:", data)  # DEBUG

        student_id = data.get('student_id')
        session_data = data.get('session_data')
        session_title = data.get('session_title', 'Untitled')

        if not student_id or not session_data:
            print("❌ Missing student_id or session_data")
            return "❌ Missing data", 400

        folder = 'chat_logs'
        os.makedirs(folder, exist_ok=True)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        unique_id = str(uuid.uuid4())[:8]
        filename = f"chat_{student_id}_{timestamp}_{unique_id}.json"
        filepath = os.path.join(folder, filename)

        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(session_data)

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO chat_session_logs (student_id, session_title, file_name, file_path, created_at)
            VALUES (%s, %s, %s, %s, NOW())
        """, (student_id, session_title, filename, filepath))
        conn.commit()

        return jsonify({
            "success": True,
            "file_path": filepath
        }), 200


        print("✅ Session saved successfully")
        return "✅ Session saved to file and DB", 200

    except Exception as e:
        traceback.print_exc()
        return f"❌ Internal Error: {e}", 500

    finally:
        try:
            cursor.close()
            conn.close()
        except:
            pass


@app.route('/get_sessions/<int:student_id>')
def get_sessions(student_id):
    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)
    cursor.execute("SELECT session_title, file_path FROM chat_session_logs WHERE student_id = %s ORDER BY created_at DESC", (student_id,))
    sessions = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify({"sessions": sessions})

@app.route('/load_session')
def load_session():
    path = request.args.get('path')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
            return jsonify({"session": json.loads(content)})
    except Exception as e:
        print("❌ Error loading session file:", e)
        return jsonify({"session": []}), 500


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('homepage'))

@app.route('/submit_escalation', methods=['POST'])
def submit_escalation():
    if 'student_id' not in session or 'email' not in session:
        return redirect(url_for('login'))

    student_id = session['student_id']
    email = session['email']
    name = request.form.get('name')
    issue = request.form.get('issue')
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO live_escalations (student_id, name, email, issue, timestamp)
            VALUES (%s, %s, %s, %s, %s)
        """, (student_id, name, email, issue, timestamp))
        conn.commit()

    except pymysql.err.IntegrityError as e:
        print("IntegrityError:", e)
        return "❌ Student ID does not exist in the student table.", 400
    finally:
        cursor.close()
        conn.close()

    # ✅ Render chat_socket.html with required data
    return render_template("chat_socket.html", student_id=student_id, issue=issue, role='admin')

@app.route('/dashboard')
def dashboard():
    if 'admin' not in session:
        return redirect(url_for('login'))

    admin_email = session['admin']  # ✅ Get email from session

    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # ✅ Get admin name from the database
    cursor.execute("SELECT name FROM admin WHERE email = %s", (admin_email,))
    admin_row = cursor.fetchone()
    admin_name = admin_row['name'] if admin_row else 'Admin'

   # ✅ Only show students whose latest message is from student AND is not seen
    cursor.execute("""
        SELECT DISTINCT s.id, s.name
        FROM student_admin_chat c
        JOIN student s ON s.id = c.student_id
        WHERE DATE(c.timestamp) = CURDATE()
          AND c.message_from = 'student'
          AND c.is_seen = FALSE
        ORDER BY c.timestamp DESC
    """)
    today_students = cursor.fetchall()


    # ✅ Total unique students who chatted with the bot
    cursor.execute("SELECT COUNT(DISTINCT student_id) AS total FROM student_chatbot_chat")
    total_bot_users = cursor.fetchone()['total'] or 1  # avoid zero division

    # ✅ Unique students who were escalated to admin (bot failed)
    cursor.execute("SELECT COUNT(DISTINCT student_id) AS failures FROM student_admin_chat")
    failures = cursor.fetchone()['failures'] or 0

    # ✅ Live requests count
    cursor.execute("SELECT COUNT(*) AS count FROM live_escalations")
    live_requests_count = cursor.fetchone()['count'] or 0

    # ✅ Calculate percentages
    failure_percentage = round((failures / total_bot_users) * 100, 2)
    handled_percentage = 100 - failure_percentage

    cursor.close()
    conn.close()

    return render_template(
        'dashboard.html',
        admin_name=admin_name,  # ✅ pass to template
        admin_email=admin_email,
        today_students=today_students,
        total_admin_chats=failures,
        live_requests_count=live_requests_count,
        failure_percentage=failure_percentage,
        handled_percentage=handled_percentage
    )


@app.route('/chat_history_students')
def chat_history_students():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # Join student table to get student name and email
    cursor.execute("""
        SELECT DISTINCT s.name, s.email
        FROM student_chatbot_chat c
        JOIN student s ON s.email = c.email
        ORDER BY c.timestamp DESC
    """)
    students = cursor.fetchall()

    cursor.close()
    conn.close()

    return render_template('chat_history.html', students=students)


@app.route('/totalcharts')
def totalcharts():
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # 🔄 Get students sorted by latest chat timestamp
    cursor.execute("""
        SELECT s.id, s.name, MAX(c.timestamp) as last_message_time
        FROM student_admin_chat c
        JOIN student s ON c.student_id = s.id
        GROUP BY s.id, s.name
        ORDER BY last_message_time DESC
    """)
    students = cursor.fetchall()

    cursor.close()
    conn.close()

    return render_template('totalcharts.html', students=students)



@app.route('/view_chat/<email>')
def view_chat(email):
    if 'admin' not in session:
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # Step 1: Get student_id and name using email
    cursor.execute("SELECT id, name FROM student WHERE email = %s", (email,))
    student = cursor.fetchone()

    if not student:
        cursor.close()
        conn.close()
        return f"No student found with email: {email}"

    student_id = student['id']
    student_name = student['name']

    # Step 2: Fetch chat history using student_id
    cursor.execute("""
        SELECT message_from AS sender, message, timestamp 
        FROM student_chatbot_chat
        WHERE student_id = %s
        ORDER BY timestamp
    """, (student_id,))
    chats = cursor.fetchall()

    cursor.close()
    conn.close()

    return render_template(
        'student_chat_detail.html',
        student_id=student_id,
        student_name=student_name,
        chats=chats
    )

@app.route('/admin_chat/<int:student_id>')
def admin_chat_detail(student_id):
    if 'admin' not in session:
        return redirect(url_for('login'))

    source = request.args.get('source', 'dashboard')
    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)

    # 🔹 Get student name
    cursor.execute("SELECT name FROM student WHERE id = %s", (student_id,))
    student = cursor.fetchone()
    student_name = student['name'] if student else f"Student {student_id}"

    # 🔁 ✅ Mark all unread messages from this student as seen
    cursor.execute("""
        UPDATE student_admin_chat 
        SET is_seen = TRUE 
        WHERE student_id = %s AND message_from = 'student' AND is_seen = FALSE
    """, (student_id,))
    conn.commit()

    # 🔹 Get chat messages
    cursor.execute("""
        SELECT message_from AS sender, message, timestamp 
        FROM student_admin_chat 
        WHERE student_id = %s 
        ORDER BY timestamp
    """, (student_id,))
    chat_data = cursor.fetchall()

    cursor.close()
    conn.close()

    return render_template(
        "admin_chat_detail.html",
        student_id=student_id,
        student_name=student_name,  # ✅ Pass name to template
        chat_data=chat_data,
        source=source
    )



@app.route('/view_bot_chat/<int:student_id>')
def view_bot_chat(student_id):
    conn = get_db_connection()
    cur = conn.cursor(pymysql.cursors.DictCursor)
    cur.execute("""
        SELECT message_from AS sender, message 
        FROM student_chatbot_chat 
        WHERE student_id = %s 
        ORDER BY timestamp
    """, (student_id,))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return jsonify(rows)

@app.route('/view_chatbot_data')
def view_chatbot_data():
    if 'student_id' not in session:
        return jsonify([])

    student_id = session['student_id']
    conn = get_db_connection()
    cursor = conn.cursor(pymysql.cursors.DictCursor)
    cursor.execute("SELECT message, message_from FROM student_chatbot_chat WHERE student_id = %s ORDER BY timestamp", (student_id,))
    data = cursor.fetchall()
    cursor.close()
    conn.close()

    return jsonify([
        {
            "message": row["message"],
            "sender": row["message_from"].lower()  # ✅ force lowercase here
        } for row in data
    ])



@socketio.on('join_room')
def handle_join(data):
    room = data['room']
    join_room(room)
    print(f"✅ User joined room: {room}")

@socketio.on('send_message')
def handle_send_message(data):
    student_id = int(data['student_id'])
    message = data['message']
    message_from = data['message_from']

    # ❌ DO NOT insert into DB here (already done in /send_admin_chat)

    # ✅ Just emit the message for real-time display
    emit('receive_message', {
        'student_id': student_id,
        'message': message,
        'message_from': message_from
    }, room=f"room_{student_id}")

import requests

@app.route("/rasa_webhook", methods=["POST"])
def rasa_webhook():
    data = request.get_json()
    user_message = data.get("message")

    try:
        rasa_url = "http://localhost:5005/webhooks/rest/webhook"
        payload = {"sender": "student_user", "message": user_message}
        headers = {"Content-Type": "application/json"}

        rasa_response = requests.post(rasa_url, json=payload, headers=headers)
        messages = rasa_response.json()

        return jsonify({"responses": messages})
    except Exception as e:
        print("❌ Error contacting Rasa:", e)
        return jsonify({
            "responses": [{
            "text": f"❌ Could not connect to Rasa: {str(e)}"
            }]
        }), 500


if __name__ == '__main__':
    # import eventlet
    # eventlet.monkey_patch()

    socketio.run(app, debug=True)