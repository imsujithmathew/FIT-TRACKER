
from flask import (
    Flask, render_template, request, redirect,
    url_for, session
)
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from pathlib import Path
import sqlite3
import os

app = Flask(__name__)

# For a real deployment, set SECRET_KEY in your environment.
app.secret_key = os.environ.get(
    "SECRET_KEY",
    "fittracker-local-development-key-change-before-deployment"
)

DATABASE = Path(__file__).resolve().parent / "fittracker.db"


def get_db_connection():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    with get_db_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS workouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exercise TEXT NOT NULL,
                duration INTEGER NOT NULL,
                calories INTEGER NOT NULL,
                user_id INTEGER REFERENCES users(id)
            )
        """)

        # Upgrade an older FitTracker database without deleting its data.
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(workouts)"
            ).fetchall()
        }

        if "user_id" not in columns:
            connection.execute(
                "ALTER TABLE workouts ADD COLUMN user_id INTEGER"
            )

        connection.commit()


def login_required(route_function):
    @wraps(route_function)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return route_function(*args, **kwargs)
    return wrapper


def get_current_user():
    user_id = session.get("user_id")
    if user_id is None:
        return None

    with get_db_connection() as connection:
        user = connection.execute(
            "SELECT id, username, email FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()

    return dict(user) if user else None


def get_workouts():
    user_id = session.get("user_id")

    with get_db_connection() as connection:
        rows = connection.execute("""
            SELECT id, exercise, duration, calories
            FROM workouts
            WHERE user_id = ?
            ORDER BY id DESC
        """, (user_id,)).fetchall()

    return [dict(row) for row in rows]


def dashboard_stats():
    workouts = get_workouts()

    total_workouts = len(workouts)
    total_calories = sum(w["calories"] for w in workouts)
    total_minutes = sum(w["duration"] for w in workouts)

    average_calories = (
        round(total_calories / total_workouts)
        if total_workouts else 0
    )

    return {
        "workouts": workouts,
        "total_workouts": total_workouts,
        "total_calories": total_calories,
        "total_minutes": total_minutes,
        "average_calories": average_calories,
        "workout_progress": round(min(total_workouts / 5 * 100, 100)),
        "calorie_progress": round(min(total_calories / 2500 * 100, 100)),
        "minute_progress": round(min(total_minutes / 150 * 100, 100)),
    }


def valid_workout_form():
    exercise = request.form.get("exercise", "").strip()

    try:
        duration = int(request.form.get("duration", ""))
        calories = int(request.form.get("calories", ""))
    except (TypeError, ValueError):
        return None

    if not exercise or duration <= 0 or calories < 0:
        return None

    return {
        "exercise": exercise,
        "duration": duration,
        "calories": calories,
    }


def get_workout_by_index(index):
    workouts = get_workouts()

    if index < 0 or index >= len(workouts):
        return None

    return workouts[index]


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("home"))

    error = None

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not username or not email or not password:
            error = "Please fill in every field."
        elif len(username) < 3:
            error = "Username must be at least 3 characters."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif password != confirm_password:
            error = "Passwords do not match."
        else:
            try:
                with get_db_connection() as connection:
                    cursor = connection.execute("""
                        INSERT INTO users (username, email, password_hash)
                        VALUES (?, ?, ?)
                    """, (
                        username,
                        email,
                        generate_password_hash(password),
                    ))
                    connection.commit()
                    user_id = cursor.lastrowid

                    # Preserve older single-user workouts by assigning
                    # unowned records to the first account created.
                    connection.execute("""
                        UPDATE workouts
                        SET user_id = ?
                        WHERE user_id IS NULL
                          AND NOT EXISTS (
                              SELECT 1 FROM users WHERE id < ?
                          )
                    """, (user_id, user_id))
                    connection.commit()

                session.clear()
                session["user_id"] = user_id
                return redirect(url_for("home"))

            except sqlite3.IntegrityError:
                error = "That username or email is already registered."

    return render_template("register.html", error=error)


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("home"))

    error = None

    if request.method == "POST":
        username_or_email = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db_connection() as connection:
            user = connection.execute("""
                SELECT id, username, password_hash
                FROM users
                WHERE username = ? OR email = ?
            """, (
                username_or_email,
                username_or_email,
            )).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("home"))

        error = "Invalid username/email or password."

    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def home():
    stats = dashboard_stats()
    user = get_current_user()

    if user is None:
        session.clear()
        return redirect(url_for("login"))

    return render_template(
        "index.html",
        display_name=user["username"],
        **stats
    )


@app.route("/workout", methods=["GET", "POST"])
@login_required
def workout():
    if request.method == "POST":
        data = valid_workout_form()

        if data is None:
            return render_template(
                "workout.html",
                error="Enter an exercise, a positive duration, and valid calories."
            ), 400

        with get_db_connection() as connection:
            connection.execute("""
                INSERT INTO workouts (exercise, duration, calories, user_id)
                VALUES (?, ?, ?, ?)
            """, (
                data["exercise"],
                data["duration"],
                data["calories"],
                session["user_id"],
            ))
            connection.commit()

        return redirect(url_for("home"))

    return render_template("workout.html")


@app.route("/delete/<int:index>", methods=["POST"])
@login_required
def delete_workout(index):
    workout_item = get_workout_by_index(index)

    if workout_item is not None:
        with get_db_connection() as connection:
            connection.execute("""
                DELETE FROM workouts
                WHERE id = ? AND user_id = ?
            """, (workout_item["id"], session["user_id"]))
            connection.commit()

    return redirect(url_for("home"))


@app.route("/edit/<int:index>", methods=["GET", "POST"])
@login_required
def edit_workout(index):
    workout_item = get_workout_by_index(index)

    if workout_item is None:
        return redirect(url_for("home"))

    if request.method == "POST":
        data = valid_workout_form()

        if data is None:
            return render_template(
                "edit.html",
                workout=workout_item,
                error="Enter an exercise, a positive duration, and valid calories."
            ), 400

        with get_db_connection() as connection:
            connection.execute("""
                UPDATE workouts
                SET exercise = ?, duration = ?, calories = ?
                WHERE id = ? AND user_id = ?
            """, (
                data["exercise"],
                data["duration"],
                data["calories"],
                workout_item["id"],
                session["user_id"],
            ))
            connection.commit()

        return redirect(url_for("home"))

    return render_template("edit.html", workout=workout_item)


@app.route("/progress")
@login_required
def progress():
    stats = dashboard_stats()
    return render_template("progress.html", **stats)


init_db()


if __name__ == "__main__":
    app.run(debug=True)
