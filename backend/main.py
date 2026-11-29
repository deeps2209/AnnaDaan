from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
import sqlite3, random, hashlib, secrets
from ai_engine import analyze_food_batch

app = FastAPI(title="AnnaDaan AI API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

conn = sqlite3.connect("annadaan.db", check_same_thread=False)

# 1. Users Table for Role-Based Authentication
conn.execute("""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    organization TEXT,
    locality TEXT
)
""")

# 2. Donations Table
conn.execute("""
CREATE TABLE IF NOT EXISTS donations (
    id TEXT PRIMARY KEY,
    donor TEXT,
    donor_type TEXT,
    title TEXT,
    category TEXT,
    servings INTEGER,
    area TEXT,
    freshness INTEGER,
    seconds_left INTEGER,
    urgency TEXT,
    matched_ngo TEXT,
    status TEXT,
    otp TEXT
)
""")
conn.commit()

def hash_pw(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

# Seed default demo accounts for easy viva/testing
default_users = [
    ("Orchid Grand Manager", "donor@annadaan.in", hash_pw("donor123"), "donor", "Orchid Grand Banquets", "Indiranagar 100ft Rd"),
    ("Robin Hood Coordinator", "ngo@annadaan.in", hash_pw("ngo123"), "ngo", "Robin Hood Army Hub", "Indiranagar 100ft Rd"),
    ("System Administrator", "admin@annadaan.in", hash_pw("admin123"), "admin", "AnnaDaan Governance", "Bengaluru Central")
]
for u in default_users:
    try:
        conn.execute("INSERT INTO users (full_name, email, password_hash, role, organization, locality) VALUES (?, ?, ?, ?, ?, ?)", u)
    except sqlite3.IntegrityError:
        pass
conn.commit()

# --- AUTHENTICATION ENDPOINTS ---
@app.post("/api/register")
def register_user(payload: dict):
    email = payload.get("email", "").strip().lower()
    if not email or not payload.get("password") or not payload.get("full_name"):
        raise HTTPException(status_code=400, detail="All required fields must be filled.")
    try:
        conn.execute(
            "INSERT INTO users (full_name, email, password_hash, role, organization, locality) VALUES (?, ?, ?, ?, ?, ?)",
            (
                payload["full_name"],
                email,
                hash_pw(payload["password"]),
                payload.get("role", "donor"),
                payload.get("organization", "Independent Donor"),
                payload.get("locality", "Indiranagar 100ft Rd"),
            )
        )
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="An account with this email already exists.")

    return {
        "token": secrets.token_hex(16),
        "user": {
            "full_name": payload["full_name"],
            "email": email,
            "role": payload.get("role", "donor"),
            "organization": payload.get("organization", "Independent Donor"),
            "locality": payload.get("locality", "Indiranagar 100ft Rd"),
        }
    }

@app.post("/api/login")
def login_user(payload: dict):
    email = payload.get("email", "").strip().lower()
    pw_hash = hash_pw(payload.get("password", ""))
    row = conn.execute(
        "SELECT full_name, email, role, organization, locality FROM users WHERE email = ? AND password_hash = ?",
        (email, pw_hash)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    return {
        "token": secrets.token_hex(16),
        "user": {
            "full_name": row[0],
            "email": row[1],
            "role": row[2],
            "organization": row[3],
            "locality": row[4]
        }
    }

# --- AI & DONATION ENDPOINTS ---
# --- AI & DONATION ENDPOINTS ---
@app.post("/api/analyze")
async def analyze_endpoint(
    food_category: str = Form(...),
    age_hours: float = Form(...),
    storage: str = Form(...),
    servings: int = Form(...),
    area: str = Form(...),
    photo: UploadFile = File(None)
):
    img_bytes = await photo.read() if photo else None
    return analyze_food_batch(food_category, age_hours, storage, servings, area, img_bytes, photo.content_type if photo else "image/jpeg")

@app.get("/api/donations")
def get_donations():
    rows = conn.execute("SELECT * FROM donations ORDER BY rowid DESC").fetchall()
    keys = ["id", "donor", "donorType", "title", "category", "servings", "area", "freshness", "secondsLeft", "urgency", "matchedNGO", "status", "otp"]
    return [dict(zip(keys, r)) for r in rows]

@app.post("/api/donations")
def create_donation(item: dict):
    item_id = f"DN-{random.randint(108, 999)}"
    otp = str(random.randint(1000, 9999))
    conn.execute(
        "INSERT INTO donations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'AVAILABLE', ?)",
        (item_id, item["donor"], item["donorType"], item["title"], item["category"],
         item["servings"], item["area"], item["freshness"], item["secondsLeft"],
         item["urgency"], item["matchedNGO"], otp)
    )
    conn.commit()
    return {"id": item_id, "otp": otp, "status": "AVAILABLE"}

@app.patch("/api/donations/{item_id}/status")
def update_status(item_id: str, status: str):
    conn.execute("UPDATE donations SET status = ? WHERE id = ?", (status, item_id))
    conn.commit()
    return {"id": item_id, "status": status}
    
    @app.patch("/api/donations/{item_id}/status")
    def update_status(item_id: str, status: str, otp: str = None):
      if status == "DELIVERED" and otp is not None:
        row = conn.execute("SELECT otp FROM donations WHERE id = ?", (item_id,)).fetchone()
        if not row or row[0] != otp.strip():
            raise HTTPException(status_code=400, detail="Invalid Handover OTP. Ask the Donor/NGO for the 4-digit code.")
    conn.execute("UPDATE donations SET status = ? WHERE id = ?", (status, item_id))
    conn.commit()
    return {"id": item_id, "status": status}