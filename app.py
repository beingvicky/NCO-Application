import ast
import csv
import hmac
import json
import os
import re
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from flask import (
    Flask, abort, render_template, request, redirect,
    url_for, session, flash
)
from dotenv import load_dotenv

try:
    import torch
    from sentence_transformers import SentenceTransformer, util
except Exception:
    torch = None
    SentenceTransformer = None
    util = None

# -------------------------
# Environment
# -------------------------
load_dotenv()
BASE_DIR = Path(__file__).resolve().parent

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "false").casefold() == "true"

# -------------------------
# Language dictionary
# -------------------------
LANGS = {
    "en": {
        "lang_name": "English",
        "welcome": "Welcome",
        "search": "Search Occupations",
        "username": "Username",
        "password": "",
        "login": "Login",
        "email": "Enter your Email",
        "label_name": "Enter your Name",
        "label_age": "Enter your Age",
        "sendotp": "Send OTP",
        "otp": "Enter OTP",
        "verify": "Verify OTP",
        "submit": "Submit",
        "results": "Top Matches",
        "num_results": "Number of results",
        "user_login": "User Login",
        "admin_login": "Admin Login",
        "sign_out": "Sign out",
        "mic_start": "Start Mic",
        "mic_stop": "Stop",
        "search_ph": "e.g. Electrician, Teacher, Engineer",
        "results_found": "results found"
    },
    "hi": {
        "lang_name": "हिंदी",
        "welcome": "स्वागत है",
        "search": "व्यवसाय खोजें",
        "username": "उपयोगकर्ता का नाम",
        "password": "",
        "login": "लॉगिन",
        "email": "अपना ईमेल दर्ज करें",
        "label_name": "अपना नाम दर्ज करें",
        "label_age": "अपनी आयु दर्ज करें",
        "sendotp": "ओटीपी भेजें",
        "otp": "ओटीपी दर्ज करें",
        "verify": "ओटीपी सत्यापित करें",
        "submit": "जमा करें",
        "results": "शीर्ष परिणाम",
        "num_results": "परिणामों की संख्या",
        "user_login": "उपयोगकर्ता लॉगिन",
        "admin_login": "प्रशासक लॉगिन",
        "sign_out": "साइन आउट",
        "mic_start": "माइक शुरू करें",
        "mic_stop": "रोकें",
        "search_ph": "जैसे इलेक्ट्रीशियन, शिक्षक, इंजीनियर",
        "results_found": "परिणाम मिले"
    }
}

@app.context_processor
def inject_langs():
    token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return dict(LANGS=LANGS, lang=session.get("lang", "en"), csrf_token=token)

@app.before_request
def protect_form_posts():
    if request.method != "POST":
        return
    expected = session.get("csrf_token", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not supplied or not hmac.compare_digest(
        str(expected).encode("utf-8"), supplied.encode("utf-8")
    ):
        abort(400)

# -------------------------
# Admin accounts are configured as JSON in ADMIN_CREDENTIALS. Example:
# {"admin-id":{"password":"","display":"Administrator"}}
try:
    ADMINS = json.loads(os.getenv("ADMIN_CREDENTIALS", "{}"))
except json.JSONDecodeError as exc:
    raise RuntimeError("ADMIN_CREDENTIALS must be valid JSON") from exc
if not isinstance(ADMINS, dict):
    raise RuntimeError("ADMIN_CREDENTIALS must be a JSON object")

# -------------------------
# Load Occupations Dataset
# -------------------------
DATA_PATH = Path(os.getenv("OCCUPATIONS_CSV", BASE_DIR / "occupations_clean.csv"))
if not DATA_PATH.is_absolute():
    DATA_PATH = BASE_DIR / DATA_PATH
if not DATA_PATH.is_file():
    raise RuntimeError(f"Occupation dataset not found: {DATA_PATH}")

required_columns = {"Code", "Job Title"}
semantic_dependencies_available = torch is not None and SentenceTransformer is not None
df = pd.read_csv(
    DATA_PATH,
    usecols=lambda column: column in required_columns or (
        semantic_dependencies_available and column == "embeddings"
    ),
)
missing_columns = required_columns.difference(df.columns)
if missing_columns:
    raise RuntimeError(
        f"{DATA_PATH.name} is missing required columns: {', '.join(sorted(missing_columns))}"
    )
df = df.dropna(subset=["Job Title"]).reset_index(drop=True)
df["Job Title"] = df["Job Title"].astype(str).str.strip()
df = df[df["Job Title"] != ""].reset_index(drop=True)

def _load_embeddings():
    if torch is None or "embeddings" not in df.columns:
        return None
    try:
        vectors = [torch.tensor(ast.literal_eval(value), dtype=torch.float32)
                   for value in df["embeddings"]]
        if not vectors or len({vector.numel() for vector in vectors}) != 1:
            return None
        matrix = torch.stack(vectors)
        if not torch.isfinite(matrix).all():
            return None
        return matrix
    except (ValueError, SyntaxError, TypeError, RuntimeError):
        return None

EMB_MATRIX = _load_embeddings()
_model = None
_semantic_model_failed = False

# -------------------------
# Helpers
# -------------------------
SUBMIT_FILE = Path(os.getenv("SUBMISSIONS_CSV", BASE_DIR / "resubmission.csv"))
if not SUBMIT_FILE.is_absolute():
    SUBMIT_FILE = BASE_DIR / SUBMIT_FILE
SUBMIT_COLUMNS = ["timestamp", "email", "name", "age", "code", "job_title"]

def clamp_int(value, default=5, lo=1, hi=50):
    try:
        v = int(value)
    except Exception:
        v = default
    return max(lo, min(hi, v))

def ensure_submit_file():
    SUBMIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not os.path.exists(SUBMIT_FILE):
        with open(SUBMIT_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=SUBMIT_COLUMNS, quoting=csv.QUOTE_ALL)
            writer.writeheader()

def read_submissions_df():
    ensure_submit_file()
    try:
        return pd.read_csv(SUBMIT_FILE, engine="python", quotechar='"', quoting=csv.QUOTE_ALL)
    except Exception:
        try:
            return pd.read_csv(SUBMIT_FILE, engine="python", on_bad_lines="skip")
        except Exception:
            return pd.DataFrame(columns=SUBMIT_COLUMNS)

def append_submission(row_dict):
    ensure_submit_file()
    record = {c: row_dict.get(c, "") for c in SUBMIT_COLUMNS}
    with open(SUBMIT_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUBMIT_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writerow(record)

def _tokens(text):
    return re.findall(r"\w+", str(text).casefold(), flags=re.UNICODE)

def _keyword_search(query, top_k):
    query_tokens = Counter(_tokens(query))
    if not query_tokens:
        return []
    scored = []
    query_text = " ".join(query_tokens)
    for idx, title in enumerate(df["Job Title"]):
        title_tokens = Counter(_tokens(title))
        overlap = sum(min(count, title_tokens[token]) for token, count in query_tokens.items())
        if overlap:
            score = overlap / (sum(query_tokens.values()) * max(1, sum(title_tokens.values())) ** 0.5)
            if query_text in title.casefold():
                score += 1.0
            scored.append((score, idx))
    scored.sort(key=lambda result: (-result[0], result[1]))
    return [(score, idx) for score, idx in scored[:top_k]]

def _search_occupations(query, top_k):
    global _model, _semantic_model_failed
    if (EMB_MATRIX is not None and SentenceTransformer is not None
            and not _semantic_model_failed):
        try:
            if _model is None:
                _model = SentenceTransformer("all-MiniLM-L6-v2")
            query_embedding = _model.encode(query, convert_to_tensor=True)
            if query_embedding.dtype != torch.float32:
                query_embedding = query_embedding.to(torch.float32)
            scores = util.cos_sim(query_embedding, EMB_MATRIX)[0]
            values, indices = torch.topk(scores, k=min(top_k, scores.shape[0]))
            return [(float(score.item()), int(index.item())) for score, index in zip(values, indices)]
        except Exception:
            app.logger.exception("Semantic search failed; using keyword search")
            _semantic_model_failed = True
    return _keyword_search(query, top_k)

# -------------------------
# Routes
# -------------------------
@app.route("/")
def home():
    return render_template("home.html")

@app.route("/set_lang/<lang>")
def set_lang(lang):
    if lang in LANGS:
        session["lang"] = lang
    referrer = request.referrer
    if referrer and urlparse(referrer).netloc == request.host:
        return redirect(referrer)
    return redirect(url_for("home"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        age  = request.form.get("age", "").strip()

        if not username or not age:
            flash("Name and age are required.", "danger")
            return redirect(url_for("login"))

        try:
            age_value = int(age)
        except (TypeError, ValueError):
            flash("Age must be a whole number.", "danger")
            return redirect(url_for("login"))

        if not 1 <= age_value <= 120 or len(username) > 100:
            flash("Enter a valid age and a name under 100 characters.", "danger")
            return redirect(url_for("login"))

        language = session.get("lang", "en")
        session.clear()
        session["lang"] = language
        session["user_name"] = username
        session["user_age"]  = str(age_value)
        session["username"]  = username
        flash("You can now save occupation selections.", "success")
        return redirect(url_for("search"))

    return render_template("login_user.html")

@app.route("/search", methods=["GET", "POST"])
def search():
    query = ""
    results = []
    top_k = 5

    if request.method == "POST":
        query = request.form.get("query", "").strip()[:256]
        top_k = clamp_int(request.form.get("top_k", 5), default=5, lo=1, hi=50)
        if query:
            for score, idx in _search_occupations(query, top_k):
                row = df.iloc[idx]
                results.append({
                    "row_idx": idx,
                    "code": row["Code"],
                    "job_title": row["Job Title"],
                    "score": f"{score:.4f}",
                })

    return render_template("search.html", query=query, results=results, top_k=top_k)

@app.route("/select/<int:row_idx>", methods=["POST"])
def select(row_idx):
    if "user_name" not in session:
        flash("Please enter your name before saving a selection.", "info")
        return redirect(url_for("login"))
    if row_idx < 0 or row_idx >= len(df):
        flash("Invalid selection.", "danger")
        return redirect(url_for("search"))

    row = df.iloc[row_idx]
    selected_data = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "email": "",
        "name": session.get("user_name", ""),
        "age": session.get("user_age", ""),
        "code": row["Code"],
        "job_title": row["Job Title"],
    }
    append_submission(selected_data)
    flash(f"Saved: {row['Job Title']} (Code: {row['Code']})", "success")
    return redirect(url_for("search"))

@app.route("/login_admin", methods=["GET", "POST"])
def login_admin():
    if request.method == "POST":
        admin_id = request.form.get("admin_id", "").strip()
        password = request.form.get("password", "").strip()
        info = ADMINS.get(admin_id)
        expected_password = str(info.get("password", "")) if isinstance(info, dict) else ""
        if (expected_password and hmac.compare_digest(
                expected_password.encode("utf-8"), password.encode("utf-8"))):
            language = session.get("lang", "en")
            session.clear()
            session["lang"] = language
            session["admin_id"] = admin_id
            session["admin_name"] = info.get("display", admin_id)
            return redirect(url_for("admin_dashboard"))
        else:
            flash("Invalid admin credentials.", "danger")
            return redirect(url_for("login_admin"))
    return render_template("admin_login.html")

@app.route("/admin")
def admin_dashboard():
    if "admin_id" not in session:
        return redirect(url_for("login_admin"))

    admin_name = session.get("admin_name", "Admin")
    df_res = read_submissions_df()
    records = [
        {
            "row_idx": int(i),
            "timestamp": r.get("timestamp", ""),
            "email": r.get("email", ""),
            "name": r.get("name", ""),
            "username": r.get("name", "") or r.get("email", ""),
            "age": r.get("age", ""),
            "code": r.get("code", ""),
            "job_title": r.get("job_title", "")
        }
        for i, r in df_res.iterrows()
    ] if not df_res.empty else []

    return render_template("admin_dashboard.html", admin_name=admin_name, records=records)

@app.route("/admin/remove/<int:row_idx>", methods=["POST"])
def remove(row_idx):
    if "admin_id" not in session:
        return redirect(url_for("login_admin"))

    df_res = read_submissions_df()
    if row_idx < 0 or row_idx >= len(df_res):
        flash("Invalid row index.", "danger")
        return redirect(url_for("admin_dashboard"))

    df_res = df_res.drop(index=row_idx).reset_index(drop=True)
    with open(SUBMIT_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUBMIT_COLUMNS, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for _, r in df_res.iterrows():
            writer.writerow({c: r.get(c, "") for c in SUBMIT_COLUMNS})

    flash("Record removed.", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("home"))

# -------------------------
# Run App
# -------------------------
if __name__ == "__main__":
    app.run(
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "false").casefold() == "true",
    )
