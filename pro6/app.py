from flask import Flask, render_template, request, redirect, url_for, session, flash
import mysql.connector
from werkzeug.security import generate_password_hash, check_password_hash
import os
from dotenv import load_dotenv

# Load env variables
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'fallback-secret-key-123')

# DB Configuration
DB_HOST = os.getenv('DB_HOST', 'localhost')
DB_USER = os.getenv('DB_USER', 'root')
DB_PASSWORD = os.getenv('DB_PASSWORD', '')
DB_NAME = os.getenv('DB_NAME', 'online_voting_db')

def get_db_connection():
    try:
        conn = mysql.connector.connect(
            host=DB_HOST,
            user=DB_USER,
            password=DB_PASSWORD,
            database=DB_NAME
        )
        return conn
    except mysql.connector.Error as err:
        print(f"Database Connection Error: {err}")
        return None

# --- Helpers ---
def is_logged_in():
    return 'user_id' in session

def is_admin():
    return session.get('is_admin', False)

@app.route('/')
def index():
    if is_logged_in():
        if is_admin():
            return redirect(url_for('admin_dashboard'))
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

# --- Authentication ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if is_logged_in():
        return redirect(url_for('index'))

    if request.method == 'POST':
        voter_id = request.form['voter_id']
        password = request.form['password']
        
        # Super simple admin creation logic - if voter_id starts with 'admin_'
        is_admin_flag = 1 if voter_id.startswith('admin_') else 0

        hashed_password = generate_password_hash(password)

        conn = get_db_connection()
        if not conn:
            flash('Database connection failed.', 'danger')
            return redirect(url_for('register'))

        cursor = conn.cursor()
        try:
            cursor.execute('''
                INSERT INTO users (voter_id, password_hash, is_admin)
                VALUES (%s, %s, %s)
            ''', (voter_id, hashed_password, is_admin_flag))
            conn.commit()
            flash('Registration successful! Please login.', 'success')
            return redirect(url_for('login'))
        except mysql.connector.IntegrityError:
            flash('Voter ID is already registered.', 'danger')
        finally:
            cursor.close()
            conn.close()
            
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if is_logged_in():
        return redirect(url_for('index'))

    if request.method == 'POST':
        voter_id = request.form['voter_id']
        password = request.form['password']

        conn = get_db_connection()
        if not conn:
            flash('Database connection failed.', 'danger')
            return redirect(url_for('login'))
            
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE voter_id = %s", (voter_id,))
        user = cursor.fetchone()
        
        cursor.close()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session['voter_id'] = user['voter_id']
            session['is_admin'] = user['is_admin']
            flash('Logged in successfully!', 'success')
            return redirect(url_for('index'))
        else:
            flash('Invalid credentials. Please try again.', 'danger')

    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))

# --- User Routes ---
@app.route('/dashboard')
def dashboard():
    if not is_logged_in() or is_admin():
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    # Check if user has voted
    cursor.execute("SELECT has_voted FROM users WHERE id = %s", (session['user_id'],))
    user = cursor.fetchone()
    
    # Get candidates
    cursor.execute("SELECT * FROM candidates")
    candidates = cursor.fetchall()
    
    cursor.close()
    conn.close()

    return render_template('dashboard.html', candidates=candidates, has_voted=user['has_voted'])

@app.route('/vote', methods=['POST'])
def vote():
    if not is_logged_in() or is_admin():
        flash('Unauthorized action.', 'danger')
        return redirect(url_for('login'))
        
    candidate_id = request.form.get('candidate_id')
    user_id = session['user_id']

    if not candidate_id:
        flash('Please select a candidate.', 'warning')
        return redirect(url_for('dashboard'))

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # Start transaction
        conn.start_transaction()

        # Check if already voted
        cursor.execute("SELECT has_voted FROM users WHERE id = %s FOR UPDATE", (user_id,))
        user = cursor.fetchone()

        if user[0]:
            flash('You have already voted!', 'danger')
            conn.rollback()
            return redirect(url_for('dashboard'))

        # Insert vote
        cursor.execute("INSERT INTO votes (user_id, candidate_id) VALUES (%s, %s)", (user_id, candidate_id))
        
        # Update user status
        cursor.execute("UPDATE users SET has_voted = TRUE WHERE id = %s", (user_id,))
        
        conn.commit()
        flash('Your vote has been cast successfully!', 'success')
    except mysql.connector.Error as err:
        conn.rollback()
        flash('An error occurred while voting.', 'danger')
        print(f"Voting Error: {err}")
    finally:
        cursor.close()
        conn.close()

    return redirect(url_for('dashboard'))

# --- Admin Routes ---
@app.route('/admin/dashboard')
def admin_dashboard():
    if not is_logged_in() or not is_admin():
        flash('Unauthorized access.', 'danger')
        return redirect(url_for('login'))

    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    # Get candidates and their vote counts
    query = """
    SELECT c.id, c.name, c.party, COUNT(v.id) as vote_count
    FROM candidates c
    LEFT JOIN votes v ON c.id = v.candidate_id
    GROUP BY c.id
    ORDER BY vote_count DESC
    """
    cursor.execute(query)
    results = cursor.fetchall()
    
    # Total voters and total votes
    cursor.execute("SELECT COUNT(*) as total FROM users WHERE is_admin = FALSE")
    total_voters = cursor.fetchone()['total']
    
    cursor.execute("SELECT COUNT(*) as total FROM votes")
    total_votes = cursor.fetchone()['total']

    cursor.close()
    conn.close()

    return render_template('admin.html', results=results, total_voters=total_voters, total_votes=total_votes)

@app.route('/admin/add_candidate', methods=['POST'])
def add_candidate():
    if not is_logged_in() or not is_admin():
        flash('Unauthorized access.', 'danger')
        return redirect(url_for('login'))

    name = request.form.get('name')
    party = request.form.get('party')

    if not name or not party:
        flash('Please provide both name and party.', 'warning')
        return redirect(url_for('admin_dashboard'))

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("INSERT INTO candidates (name, party) VALUES (%s, %s)", (name, party))
        conn.commit()
        flash(f'Candidate {name} added successfully!', 'success')
    except mysql.connector.Error as err:
        flash('Failed to add candidate.', 'danger')
        print(f"Error adding candidate: {err}")
    finally:
        cursor.close()
        conn.close()

    return redirect(url_for('admin_dashboard'))

@app.route('/results')
def public_results():
    conn = get_db_connection()
    cursor = conn.cursor(dictionary=True)
    
    query = """
    SELECT c.name, c.party, COUNT(v.id) as vote_count
    FROM candidates c
    LEFT JOIN votes v ON c.id = v.candidate_id
    GROUP BY c.id
    ORDER BY vote_count DESC
    """
    cursor.execute(query)
    results = cursor.fetchall()
    
    cursor.close()
    conn.close()
    
    return render_template('results.html', results=results)

if __name__ == '__main__':
    app.run(debug=True)
