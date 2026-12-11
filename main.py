import hashlib
import secrets
import mysql.connector
from fastapi import FastAPI, HTTPException, Request, Response, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="AgriBid API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000", "http://127.0.0.1:5500"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Active login sessions: {session_token: {user_id, name, email, role}}
SESSIONS = {}

def get_db():
    try:
        return mysql.connector.connect(
            host="127.0.0.1",
            user="root",
            password="",          # Default XAMPP MySQL password is empty
            database="agribid_db"
        )
    except mysql.connector.Error as err:
        raise HTTPException(status_code=500, detail=f"Database connection failed: {err}")

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def get_current_user(request: Request):
    token = request.cookies.get("session_token")
    if not token or token not in SESSIONS:
        raise HTTPException(status_code=401, detail="Not logged in")
    return SESSIONS[token]

class LoginRequest(BaseModel):
    email: str
    password: str

# --- Health Check (Tests MariaDB Connection) ---
@app.get("/api/health")
def health_check():
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT COUNT(*) AS total_users FROM `User`")
        result = cur.fetchone()
        return {"status": "connected", "database": "agribid_db", "total_users": result["total_users"]}
    finally:
        cur.close()
        conn.close()

# --- Login ---
@app.post("/api/login")
def login(data: LoginRequest, response: Response):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT user_id, name, email, password FROM `User` WHERE email = %s",
            (data.email,)
        )
        user = cur.fetchone()
        if not user or user["password"] != hash_password(data.password):
            raise HTTPException(status_code=401, detail="Invalid email or password")

        # Detect role from subtype tables
        uid = user["user_id"]
        role = "User"
        for table, role_name in [("UNO", "UNO"), ("Krishi_Officer", "Krishi Officer"), ("Buyer", "Buyer")]:
            cur.execute(f"SELECT user_id FROM {table} WHERE user_id = %s", (uid,))
            if cur.fetchone():
                role = role_name
                break

        token = secrets.token_hex(32)
        SESSIONS[token] = {
            "user_id": uid,
            "name": user["name"],
            "email": user["email"],
            "role": role
        }

        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
            (uid, "LOGIN", "User", f"Role: {role}")
        )
        conn.commit()

        response.set_cookie(key="session_token", value=token, httponly=True, samesite="lax")
        return {"message": "Login successful", "user": SESSIONS[token]}
    finally:
        cur.close()
        conn.close()

# --- Current Session Check ---
@app.get("/api/me")
def get_me(user=Depends(get_current_user)):
    return user

# --- Logout ---
@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get("session_token")
    if token and token in SESSIONS:
        uid = SESSIONS[token]["user_id"]
        del SESSIONS[token]
        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
                (uid, "LOGOUT", "User", "Session ended")
            )
            conn.commit()
        finally:
            cur.close()
            conn.close()

    response.delete_cookie("session_token")
    return {"message": "Logged out successfully"}
# ==========================================
# FEATURE 1 (Member 1): Regulation-Driven Bidding
# ==========================================
class RuleRequest(BaseModel):
    crop_id: int
    reference_price: float
    min_price_percent: float
    max_price_percent: float
    min_bid_increment: float
    max_bidding_duration: int  # in hours

class BidRequest(BaseModel):
    crop_id: int
    bid_amount: float

@app.get("/api/crops-with-rules")
def get_crops_with_rules(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT c.crop_id, c.crop_name, c.category, c.unit,
                   r.rule_id, r.reference_price, r.min_bid_increment,
                   r.min_price_percent, r.max_price_percent, r.max_bidding_duration,
                   ROUND(r.reference_price * (r.min_price_percent / 100), 2) AS min_allowed_price,
                   ROUND(r.reference_price * (r.max_price_percent / 100), 2) AS max_allowed_price,
                   DATE_FORMAT(DATE_ADD(r.effective_date, INTERVAL r.max_bidding_duration HOUR), '%Y-%m-%d %H:%i') AS deadline,
                   (NOW() > DATE_ADD(r.effective_date, INTERVAL r.max_bidding_duration HOUR)) AS is_expired,
                   COALESCE((SELECT MAX(b.bid_amount) FROM Bid b WHERE b.crop_id = c.crop_id), 0) AS highest_bid
            FROM Crop_Category c
            JOIN Bid_Rules r ON c.crop_id = r.crop_id AND r.is_active = TRUE
            ORDER BY c.crop_id
        """)
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.post("/api/rules")
def set_bid_rule(data: RuleRequest, user=Depends(get_current_user)):
    if user["role"] != "UNO":
        raise HTTPException(status_code=403, detail="Only UNO can set bidding rules")
    if data.reference_price <= 0 or data.min_price_percent >= data.max_price_percent:
        raise HTTPException(status_code=400, detail="Invalid price or percentage range")
    if data.min_bid_increment < 0 or data.max_bidding_duration < 0:
        raise HTTPException(status_code=400, detail="Increment and duration cannot be negative")

    conn = get_db()
    cur = conn.cursor()
    try:
        # Deactivate previous active rule(s) for this crop to preserve history
        cur.execute("UPDATE Bid_Rules SET is_active = FALSE WHERE crop_id = %s", (data.crop_id,))
        cur.execute("""
            INSERT INTO Bid_Rules
                (crop_id, uno_id, min_bid_increment, max_bidding_duration,
                 min_price_percent, max_price_percent, reference_price, effective_date, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, %s, CURDATE(), TRUE)
        """, (
            data.crop_id, user["user_id"], data.min_bid_increment, data.max_bidding_duration,
            data.min_price_percent, data.max_price_percent, data.reference_price
        ))
        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
            (user["user_id"], "SET_RULE", "Bid_Rules",
             f"crop_id={data.crop_id}, ref={data.reference_price}, range={data.min_price_percent}%-{data.max_price_percent}%, inc={data.min_bid_increment}, hrs={data.max_bidding_duration}")
        )
        conn.commit()
        return {"message": "New UNO bidding rule saved and activated!"}
    finally:
        cur.close()
        conn.close()

@app.post("/api/bids")
def place_bid(data: BidRequest, user=Depends(get_current_user)):
    if user["role"] != "Buyer":
        raise HTTPException(status_code=403, detail="Only Buyers can place bids")

    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT *,
                   (NOW() > DATE_ADD(effective_date, INTERVAL max_bidding_duration HOUR)) AS is_expired
            FROM Bid_Rules
            WHERE crop_id = %s AND is_active = TRUE
            ORDER BY rule_id DESC LIMIT 1
        """, (data.crop_id,))
        rule = cur.fetchone()
        if not rule:
            raise HTTPException(status_code=400, detail="No active UNO bidding rule found for this crop")

        # 1. Check deadline
        if rule["is_expired"]:
            raise HTTPException(status_code=400, detail="Bid rejected: bidding deadline has passed!")

        # 2. Check allowed price range (% of reference price)
        ref_price = float(rule["reference_price"])
        min_allowed = round(ref_price * (float(rule["min_price_percent"]) / 100.0), 2)
        max_allowed = round(ref_price * (float(rule["max_price_percent"]) / 100.0), 2)
        min_inc = float(rule["min_bid_increment"])

        if data.bid_amount < min_allowed or data.bid_amount > max_allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Bid rejected by UNO rule! Allowed range: {min_allowed:.2f} to {max_allowed:.2f}"
            )

        # 3. Check minimum bid increment over current highest bid
        cur.execute("SELECT MAX(bid_amount) AS highest FROM Bid WHERE crop_id = %s", (data.crop_id,))
        row = cur.fetchone()
        highest = float(row["highest"]) if row["highest"] is not None else 0.0
        if highest > 0 and data.bid_amount < round(highest + min_inc, 2):
            raise HTTPException(
                status_code=400,
                detail=f"Bid rejected! Minimum next bid is {highest + min_inc:.2f} (highest {highest:.2f} + increment {min_inc:.2f})"
            )

        # 4. Save valid bid + AuditLog
        cur.execute(
            "INSERT INTO Bid (buyer_id, crop_id, uno_id, bid_amount, is_flagged) VALUES (%s, %s, %s, %s, FALSE)",
            (user["user_id"], data.crop_id, rule["uno_id"], data.bid_amount)
        )
        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
            (user["user_id"], "PLACE_BID", "Bid", f"crop_id={data.crop_id}, amount={data.bid_amount}")
        )
        conn.commit()
        return {"message": f"Bid of {data.bid_amount:.2f} accepted!"}
    finally:
        cur.close()
        conn.close()
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")