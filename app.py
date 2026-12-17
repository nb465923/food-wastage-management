from flask import Flask, render_template, request, redirect, session
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "food-project-secret-key-change-later"


def get_db():
    conn = sqlite3.connect("food.db")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS donations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            food_name TEXT NOT NULL,
            quantity TEXT NOT NULL,
            location TEXT NOT NULL,
            contact TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL
        )
    """)

    for sql in [
        "ALTER TABLE donations ADD COLUMN category TEXT DEFAULT 'Other'",
        "ALTER TABLE donations ADD COLUMN donor_id INTEGER",
        "ALTER TABLE users ADD COLUMN username TEXT",
        "ALTER TABLE users ADD COLUMN mobile TEXT"
    ]:
        try:
            conn.execute(sql)
        except sqlite3.OperationalError:
            pass

    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
        ON users(username)
    """)

    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_users_mobile
        ON users(mobile)
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS food_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            donation_id INTEGER NOT NULL,
            recipient_id INTEGER NOT NULL,
            status TEXT DEFAULT 'Pending'
        )
    """)

    conn.commit()
    conn.close()


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        mobile = request.form.get("mobile", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        role = request.form.get("role")

        if not all([username, mobile, password, confirm_password]):
            return "Please fill all required fields.", 400

        # Mobile number must contain exactly 10 ASCII digits.
        if not mobile.isascii() or not mobile.isdigit() or len(mobile) != 10:
            return "Mobile number must contain exactly 10 digits.", 400

        # Password must be at least 6 characters long.
        if len(password) < 6:
            return "Password must be at least 6 characters long.", 400

        if password != confirm_password:
            return "Passwords do not match.", 400

        if role not in ["donor", "restaurant", "recipient"]:
            return "Please select a valid role.", 400

        email = f"{username}@local.foodshare"
        hashed_password = generate_password_hash(password)
        conn = get_db()

        try:
            cursor = conn.execute("""
                INSERT INTO users
                (name, email, password, role, username, mobile)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (username, email, hashed_password, role, username, mobile))

            user_id = cursor.lastrowid
            conn.commit()

        except sqlite3.IntegrityError:
            conn.close()
            return "Username or mobile number is already registered.", 400

        conn.close()

        session["user_id"] = user_id
        session["name"] = username
        session["role"] = role

        return redirect("/")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        login_id = request.form.get("login_id", "").strip()
        password = request.form.get("password", "")
        conn = get_db()

        user = conn.execute("""
            SELECT id, name, password, role
            FROM users
            WHERE username = ? OR mobile = ?
        """, (login_id, login_id)).fetchone()

        conn.close()

        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["name"] = user["name"]
            session["role"] = user["role"]
            return redirect("/")

        return "Invalid username/mobile number or password.", 400

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/donate", methods=["GET", "POST"])
def donate():
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") not in ["donor", "restaurant"]:
        return "Only donors and restaurants can donate food.", 403

    if request.method == "POST":
        food_name = request.form.get("food_name", "").strip()
        quantity = request.form.get("quantity", "").strip()
        location = request.form.get("location", "").strip()
        contact = request.form.get("contact", "").strip()

        if not all([food_name, quantity, location, contact]):
            return "Please fill all food donation fields.", 400

        conn = get_db()

        conn.execute("""
            INSERT INTO donations
            (food_name, quantity, location, contact, donor_id)
            VALUES (?, ?, ?, ?, ?)
        """, (
            food_name,
            quantity,
            location,
            contact,
            session["user_id"]
        ))

        conn.commit()
        conn.close()

        return redirect("/available")

    return render_template("donate.html")


@app.route("/available")
def available():
    if not session.get("user_id"):
        return redirect("/login")

    conn = get_db()
    search = request.args.get("search", "").strip()

    if search:
        foods = conn.execute("""
            SELECT * FROM donations
            WHERE food_name LIKE ?
            ORDER BY id DESC
        """, ("%" + search + "%",)).fetchall()
    else:
        foods = conn.execute("""
            SELECT * FROM donations ORDER BY id DESC
        """).fetchall()

    conn.close()

    return render_template("available.html", foods=foods)


@app.route("/request/<int:food_id>", methods=["POST"])
def request_food(food_id):
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") != "recipient":
        return "Only recipients can request food.", 403

    conn = get_db()

    food = conn.execute(
        "SELECT id, donor_id FROM donations WHERE id = ?",
        (food_id,)
    ).fetchone()

    if food is None:
        conn.close()
        return "Food donation not found.", 404

    if food["donor_id"] is None:
        conn.close()
        return (
            "This is an older donation without a linked donor account. "
            "Please ask the donor to add the food again while logged in."
        ), 400

    if food["donor_id"] == session["user_id"]:
        conn.close()
        return "You cannot request your own donation.", 400

    existing = conn.execute("""
        SELECT id FROM food_requests
        WHERE donation_id = ? AND recipient_id = ?
          AND status IN ('Pending', 'Accepted')
    """, (food_id, session["user_id"])).fetchone()

    if existing:
        conn.close()
        return "You have already requested this food.", 400

    conn.execute("""
        INSERT INTO food_requests (donation_id, recipient_id, status)
        VALUES (?, ?, 'Pending')
    """, (food_id, session["user_id"]))

    conn.commit()
    conn.close()

    return redirect("/my-requests")


@app.route("/donor-requests")
def donor_requests():
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") not in ["donor", "restaurant"]:
        return "Access denied.", 403

    conn = get_db()

    requests_list = conn.execute("""
        SELECT
            fr.id AS request_id,
            fr.status,
            d.food_name,
            d.quantity,
            u.name AS recipient_name,
            u.mobile AS recipient_mobile
        FROM food_requests fr
        JOIN donations d ON fr.donation_id = d.id
        JOIN users u ON fr.recipient_id = u.id
        WHERE d.donor_id = ?
        ORDER BY fr.id DESC
    """, (session["user_id"],)).fetchall()

    conn.close()

    return render_template(
        "donor_requests.html",
        requests_list=requests_list
    )


@app.route("/request-status/<int:request_id>/<action>", methods=["POST"])
def request_status(request_id, action):
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") not in ["donor", "restaurant"]:
        return "Access denied.", 403

    if action not in ["accept", "reject"]:
        return "Invalid request action.", 400

    new_status = "Accepted" if action == "accept" else "Rejected"
    conn = get_db()

    food_request = conn.execute("""
        SELECT fr.id
        FROM food_requests fr
        JOIN donations d ON fr.donation_id = d.id
        WHERE fr.id = ? AND d.donor_id = ?
          AND fr.status = 'Pending'
    """, (request_id, session["user_id"])).fetchone()

    if food_request is None:
        conn.close()
        return "Request not found or already processed.", 404

    conn.execute(
        "UPDATE food_requests SET status = ? WHERE id = ?",
        (new_status, request_id)
    )

    conn.commit()
    conn.close()

    return redirect("/donor-requests")


@app.route("/my-requests")
def my_requests():
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") != "recipient":
        return "Access denied.", 403

    conn = get_db()

    requests_list = conn.execute("""
        SELECT
            fr.id AS request_id,
            fr.status,
            d.food_name,
            d.quantity,
            d.location,
            d.contact,
            u.name AS donor_name
        FROM food_requests fr
        JOIN donations d ON fr.donation_id = d.id
        LEFT JOIN users u ON d.donor_id = u.id
        WHERE fr.recipient_id = ?
        ORDER BY fr.id DESC
    """, (session["user_id"],)).fetchall()

    conn.close()

    return render_template(
        "my_requests.html",
        requests_list=requests_list
    )


@app.route("/delete/<int:food_id>", methods=["POST"])
def delete_food(food_id):
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") not in ["donor", "restaurant"]:
        return "Only donors and restaurants can delete food.", 403

    conn = get_db()

    food = conn.execute("""
        SELECT id FROM donations
        WHERE id = ? AND donor_id = ?
    """, (food_id, session["user_id"])).fetchone()

    if food is None:
        conn.close()
        return "Food donation not found or you do not own it.", 404

    conn.execute(
        "DELETE FROM food_requests WHERE donation_id = ?",
        (food_id,)
    )

    conn.execute(
        "DELETE FROM donations WHERE id = ?",
        (food_id,)
    )

    conn.commit()
    conn.close()

    return redirect("/available")


@app.route("/edit/<int:food_id>", methods=["GET", "POST"])
def edit_food(food_id):
    if not session.get("user_id"):
        return redirect("/login")

    if session.get("role") not in ["donor", "restaurant"]:
        return "Only donors and restaurants can edit food.", 403

    conn = get_db()

    food = conn.execute("""
        SELECT * FROM donations
        WHERE id = ? AND donor_id = ?
    """, (food_id, session["user_id"])).fetchone()

    if food is None:
        conn.close()
        return "Food donation not found or you do not own it.", 404

    if request.method == "POST":
        food_name = request.form.get("food_name", "").strip()
        quantity = request.form.get("quantity", "").strip()
        location = request.form.get("location", "").strip()
        contact = request.form.get("contact", "").strip()

        if not all([food_name, quantity, location, contact]):
            conn.close()
            return "Please fill all food donation fields.", 400

        conn.execute("""
            UPDATE donations
            SET food_name = ?, quantity = ?, location = ?, contact = ?
            WHERE id = ? AND donor_id = ?
        """, (
            food_name,
            quantity,
            location,
            contact,
            food_id,
            session["user_id"]
        ))

        conn.commit()
        conn.close()

        return redirect("/available")

    conn.close()

    return render_template("edit.html", food=food)


if __name__ == "__main__":
    init_db()
    app.run(debug=True)