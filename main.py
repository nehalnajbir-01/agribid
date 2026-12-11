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
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")