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

SESSIONS = {}

def get_db():
    try:
        return mysql.connector.connect(
            host="127.0.0.1",
            user="root",
            password="",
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

# ==========================================
# SHARED BID VALIDATION & AUTO-FLAGGING HELPER
# ==========================================
def validate_and_insert_bid(cur, user, crop_id: int, bid_amount: float, lot_info: dict = None):
    # FEATURE 2 GATE: Block bids if crop has no verified Krishi Officer inspection
    cur.execute(
        "SELECT COALESCE(SUM(verified_quantity), 0) AS total_qty FROM Crop_Quality WHERE crop_id = %s",
        (crop_id,)
    )
    ver = cur.fetchone()
    if float(ver["total_qty"]) <= 0:
        raise HTTPException(
            status_code=400,
            detail="Bid rejected by Verification Gate: Crop has not been verified by a Krishi Officer yet!"
        )

    # FEATURE 1 RULES: Check active UNO rule, deadline, range, and increment
    cur.execute("""
        SELECT *,
               (NOW() > DATE_ADD(effective_date, INTERVAL max_bidding_duration HOUR)) AS is_expired
        FROM Bid_Rules
        WHERE crop_id = %s AND is_active = TRUE
        ORDER BY rule_id DESC LIMIT 1
    """, (crop_id,))
    rule = cur.fetchone()
    if not rule:
        raise HTTPException(status_code=400, detail="No active UNO bidding rule found for this crop")

    if rule["is_expired"]:
        raise HTTPException(status_code=400, detail="Bid rejected: bidding deadline has passed!")

    ref_price = float(rule["reference_price"])
    min_allowed = round(ref_price * (float(rule["min_price_percent"]) / 100.0), 2)
    max_allowed = round(ref_price * (float(rule["max_price_percent"]) / 100.0), 2)
    min_inc = float(rule["min_bid_increment"])

    if bid_amount < min_allowed or bid_amount > max_allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Bid rejected by UNO rule! Unit price ({bid_amount:.2f}) must be between {min_allowed:.2f} and {max_allowed:.2f}"
        )

    cur.execute("""
        SELECT bid_amount, buyer_id
        FROM Bid
        WHERE crop_id = %s
        ORDER BY bid_amount DESC, bid_id DESC
        LIMIT 1
    """, (crop_id,))
    top_bid = cur.fetchone()
    highest = float(top_bid["bid_amount"]) if top_bid else 0.0
    top_buyer_id = top_bid["buyer_id"] if top_bid else None

    if highest > 0 and bid_amount < round(highest + min_inc, 2):
        raise HTTPException(
            status_code=400,
            detail=f"Bid rejected! Minimum next unit bid is {highest + min_inc:.2f} (highest {highest:.2f} + increment {min_inc:.2f})"
        )

    # FEATURE 5 AUTO-FLAGGING: Detect suspicious bidding patterns
    reasons = []
    if highest > 0 and min_inc > 0 and (bid_amount - highest) >= round(min_inc * 3, 2):
        reasons.append(f"Abrupt price jump (+{bid_amount - highest:.2f}, >= 3x min increment)")
    if top_buyer_id == user["user_id"]:
        reasons.append("Consecutive self-bidding by same buyer")

    cur.execute("""
        SELECT COUNT(*) AS recent_count
        FROM Bid
        WHERE buyer_id = %s AND crop_id = %s
          AND bid_time >= DATE_SUB(NOW(), INTERVAL 10 MINUTE)
    """, (user["user_id"], crop_id))
    if cur.fetchone()["recent_count"] >= 2:
        reasons.append("Rapid bidding (3+ bids within 10 minutes)")

    is_flagged = len(reasons) > 0
    flag_reason = "; ".join(reasons) if is_flagged else None

    cur.execute(
        "INSERT INTO Bid (buyer_id, crop_id, uno_id, bid_amount, is_flagged, flag_reason) VALUES (%s, %s, %s, %s, %s, %s)",
        (user["user_id"], crop_id, rule["uno_id"], bid_amount, is_flagged, flag_reason)
    )

    if lot_info:
        action_name = "PLACE_LOT_BID"
        audit_note = (
            f"lot={lot_info['lot_group']}, qty={lot_info['total_qty']}, "
            f"total={lot_info['total_bid_amount']:.2f}, unit={bid_amount:.2f}"
        )
    else:
        action_name = "PLACE_BID"
        audit_note = f"crop_id={crop_id}, amount={bid_amount:.2f}"

    if is_flagged:
        audit_note += f" [AUTO-FLAGGED: {flag_reason}]"

    cur.execute(
        "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
        (user["user_id"], action_name, "Bid", audit_note)
    )

    if lot_info:
        base_msg = f"Combined lot bid of {lot_info['total_bid_amount']:.2f} on {lot_info['lot_group']} ({bid_amount:.2f}/unit)"
    else:
        base_msg = f"Bid of {bid_amount:.2f}"

    if is_flagged:
        return {
            "message": f"{base_msg} recorded, but AUTO-FLAGGED for UNO review: {flag_reason}",
            "is_flagged": True
        }
    return {"message": f"{base_msg} accepted!", "is_flagged": False}

# ==========================================
# AUTH & HEALTH
# ==========================================
class LoginRequest(BaseModel):
    email: str
    password: str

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

@app.get("/api/me")
def get_me(user=Depends(get_current_user)):
    return user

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
# FEATURES 1, 2 & 5: Crops, Rules, Bids & Inspections
# ==========================================
class RuleRequest(BaseModel):
    crop_id: int
    reference_price: float
    min_price_percent: float
    max_price_percent: float
    min_bid_increment: float
    max_bidding_duration: int

class BidRequest(BaseModel):
    crop_id: int
    bid_amount: float

class InspectionRequest(BaseModel):
    crop_id: int
    verified_quantity: float
    verified_grade: str
    lot_group: str = ""
    remarks: str = ""

class FlagUpdateRequest(BaseModel):
    is_flagged: bool
    flag_reason: str = ""

class LotAssignRequest(BaseModel):
    lot_group: str

class LotBidRequest(BaseModel):
    lot_group: str
    total_bid_amount: float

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
                   COALESCE((SELECT MAX(b.bid_amount) FROM Bid b WHERE b.crop_id = c.crop_id), 0) AS highest_bid,
                   COALESCE((SELECT SUM(q.verified_quantity) FROM Crop_Quality q WHERE q.crop_id = c.crop_id), 0) AS verified_quantity,
                   (SELECT q.verified_grade FROM Crop_Quality q WHERE q.crop_id = c.crop_id ORDER BY q.inspection_id DESC LIMIT 1) AS verified_grade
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
        result = validate_and_insert_bid(cur, user, data.crop_id, data.bid_amount)
        conn.commit()
        return result
    finally:
        cur.close()
        conn.close()

@app.get("/api/inspections")
def get_inspections(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT q.inspection_id, c.crop_name, c.unit, u.name AS officer_name,
                   DATE_FORMAT(q.inspection_date, '%Y-%m-%d') AS inspection_date,
                   q.verified_quantity, q.verified_grade,
                   COALESCE(q.LOT_group, '-') AS lot_group,
                   COALESCE(q.remarks, '-') AS remarks
            FROM Crop_Quality q
            JOIN Crop_Category c ON q.crop_id = c.crop_id
            JOIN `User` u ON q.officer_id = u.user_id
            ORDER BY q.inspection_id DESC
        """)
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.post("/api/inspections")
def verify_crop(data: InspectionRequest, user=Depends(get_current_user)):
    if user["role"] != "Krishi Officer":
        raise HTTPException(status_code=403, detail="Only a Krishi Officer can verify crop quality")
    if data.verified_quantity <= 0 or not data.verified_grade.strip():
        raise HTTPException(status_code=400, detail="Verified quantity must be positive and grade is required")

    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO Crop_Quality
                (officer_id, crop_id, inspection_date, verified_quantity, verified_grade, remarks, LOT_group)
            VALUES (%s, %s, CURDATE(), %s, %s, %s, %s)
        """, (
            user["user_id"], data.crop_id, data.verified_quantity,
            data.verified_grade.strip(),
            data.remarks.strip() or None,
            data.lot_group.strip() or None
        ))
        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, new_value) VALUES (%s, %s, %s, %s)",
            (user["user_id"], "VERIFY_CROP", "Crop_Quality",
             f"crop_id={data.crop_id}, qty={data.verified_quantity}, grade={data.verified_grade}, lot={data.lot_group}")
        )
        conn.commit()
        return {"message": "Crop verified! Bidding is now unlocked for this crop."}
    finally:
        cur.close()
        conn.close()

# ==========================================
# FEATURE 4 (Member 2): Historical Price Comparison
# ==========================================
@app.get("/api/price-comparison")
def get_price_comparison(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT c.crop_id, c.crop_name, c.unit,
                   r.reference_price AS current_ref_price,
                   COUNT(b.bid_id) AS total_bids,
                   ROUND(COALESCE(AVG(b.bid_amount), 0), 2) AS avg_bid_price,
                   ROUND(COALESCE(MIN(b.bid_amount), 0), 2) AS min_bid_price,
                   ROUND(COALESCE(MAX(b.bid_amount), 0), 2) AS max_bid_price,
                   ROUND(COALESCE(((AVG(b.bid_amount) - r.reference_price) / r.reference_price) * 100, 0), 1) AS avg_vs_ref_pct
            FROM Crop_Category c
            JOIN Bid_Rules r ON c.crop_id = r.crop_id AND r.is_active = TRUE
            LEFT JOIN Bid b ON c.crop_id = b.crop_id
            GROUP BY c.crop_id, c.crop_name, c.unit, r.reference_price
            ORDER BY c.crop_id
        """)
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.get("/api/price-history/{crop_id}")
def get_price_history(crop_id: int, user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT DATE_FORMAT(bid_time, '%Y-%m-%d') AS bid_date,
                   COUNT(*) AS bid_count,
                   ROUND(MIN(bid_amount), 2) AS min_bid,
                   ROUND(AVG(bid_amount), 2) AS avg_bid,
                   ROUND(MAX(bid_amount), 2) AS max_bid
            FROM Bid
            WHERE crop_id = %s
            GROUP BY DATE_FORMAT(bid_time, '%Y-%m-%d')
            ORDER BY bid_date DESC
        """, (crop_id,))
        daily_bids = cur.fetchall()

        cur.execute("""
            SELECT DATE_FORMAT(r.effective_date, '%Y-%m-%d') AS effective_date,
                   r.reference_price,
                   r.min_price_percent,
                   r.max_price_percent,
                   r.is_active,
                   u.name AS uno_name
            FROM Bid_Rules r
            JOIN `User` u ON r.uno_id = u.user_id
            WHERE r.crop_id = %s
            ORDER BY r.effective_date DESC, r.rule_id DESC
        """, (crop_id,))
        rule_history = cur.fetchall()

        return {"daily_bids": daily_bids, "rule_history": rule_history}
    finally:
        cur.close()
        conn.close()

# ==========================================
# FEATURE 5 (Member 2): Suspicious Bid Monitoring & Manual Flagging
# ==========================================
@app.get("/api/bids")
def list_bids(flagged_only: bool = False, user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        where_clause = "WHERE b.is_flagged = TRUE" if flagged_only else ""
        cur.execute(f"""
            SELECT b.bid_id,
                   c.crop_name,
                   c.unit,
                   u.name AS buyer_name,
                   b.bid_amount,
                   DATE_FORMAT(b.bid_time, '%Y-%m-%d %H:%i') AS bid_time,
                   b.is_flagged,
                   COALESCE(b.flag_reason, '-') AS flag_reason
            FROM Bid b
            JOIN Crop_Category c ON b.crop_id = c.crop_id
            JOIN `User` u ON b.buyer_id = u.user_id
            {where_clause}
            ORDER BY b.is_flagged DESC, b.bid_id DESC
        """)
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()

@app.patch("/api/bids/{bid_id}/flag")
def update_bid_flag(bid_id: int, data: FlagUpdateRequest, user=Depends(get_current_user)):
    if user["role"] != "UNO":
        raise HTTPException(status_code=403, detail="Only UNO can flag or clear bids")

    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT bid_id, is_flagged, flag_reason FROM Bid WHERE bid_id = %s", (bid_id,))
        existing = cur.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Bid not found")

        reason = (data.flag_reason.strip() or "Manually flagged by UNO") if data.is_flagged else None
        cur.execute(
            "UPDATE Bid SET is_flagged = %s, flag_reason = %s WHERE bid_id = %s",
            (data.is_flagged, reason, bid_id)
        )
        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, old_value, new_value) VALUES (%s, %s, %s, %s, %s)",
            (
                user["user_id"],
                "UNO_FLAG_BID" if data.is_flagged else "UNO_CLEAR_FLAG",
                "Bid",
                f"bid_id={bid_id}, flagged={existing['is_flagged']}, reason={existing['flag_reason']}",
                f"bid_id={bid_id}, flagged={data.is_flagged}, reason={reason}"
            )
        )
        conn.commit()
        return {"message": f"Bid #{bid_id} {'flagged' if data.is_flagged else 'cleared'} successfully."}
    finally:
        cur.close()
        conn.close()

# ==========================================
# FEATURE 7 (Member 3): Crop Lot Aggregation & Combined Bidding
# ==========================================
@app.get("/api/lots")
def get_aggregated_lots(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT q.LOT_group AS lot_group,
                   c.crop_id,
                   c.crop_name,
                   c.unit,
                   COUNT(q.inspection_id) AS batch_count,
                   ROUND(SUM(q.verified_quantity), 2) AS total_quantity,
                   GROUP_CONCAT(DISTINCT q.verified_grade ORDER BY q.verified_grade SEPARATOR ', ') AS grades,
                   r.reference_price,
                   r.min_bid_increment,
                   ROUND(r.reference_price * (r.min_price_percent / 100), 2) AS min_allowed_price,
                   ROUND(r.reference_price * (r.max_price_percent / 100), 2) AS max_allowed_price,
                   (NOW() > DATE_ADD(r.effective_date, INTERVAL r.max_bidding_duration HOUR)) AS is_expired,
                   COALESCE((SELECT MAX(b.bid_amount) FROM Bid b WHERE b.crop_id = c.crop_id), 0) AS highest_unit_bid
            FROM Crop_Quality q
            JOIN Crop_Category c ON q.crop_id = c.crop_id
            JOIN Bid_Rules r ON c.crop_id = r.crop_id AND r.is_active = TRUE
            WHERE q.LOT_group IS NOT NULL AND TRIM(q.LOT_group) <> ''
            GROUP BY q.LOT_group, c.crop_id, c.crop_name, c.unit,
                     r.reference_price, r.min_bid_increment,
                     r.min_price_percent, r.max_price_percent,
                     r.effective_date, r.max_bidding_duration
            ORDER BY c.crop_id, q.LOT_group
        """)
        lots = cur.fetchall()
        for lot in lots:
            qty = float(lot["total_quantity"])
            highest = float(lot["highest_unit_bid"])
            min_allowed = float(lot["min_allowed_price"])
            max_allowed = float(lot["max_allowed_price"])
            min_inc = float(lot["min_bid_increment"])

            min_next_unit = round(highest + min_inc, 2) if highest > 0 else min_allowed
            lot["min_next_unit_bid"] = min_next_unit
            lot["min_next_total_bid"] = round(min_next_unit * qty, 2)
            lot["max_total_bid"] = round(max_allowed * qty, 2)
            lot["current_lot_value"] = round((highest if highest > 0 else float(lot["reference_price"])) * qty, 2)
        return lots
    finally:
        cur.close()
        conn.close()

@app.patch("/api/inspections/{inspection_id}/lot")
def assign_inspection_lot(inspection_id: int, data: LotAssignRequest, user=Depends(get_current_user)):
    if user["role"] not in ("Krishi Officer", "UNO"):
        raise HTTPException(status_code=403, detail="Only Krishi Officer or UNO can assign lot groups")

    new_lot = data.lot_group.strip()
    if not new_lot:
        raise HTTPException(status_code=400, detail="LOT group name cannot be empty")

    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT inspection_id, crop_id, LOT_group FROM Crop_Quality WHERE inspection_id = %s", (inspection_id,))
        existing = cur.fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Inspection record not found")

        cur.execute(
            "SELECT DISTINCT crop_id FROM Crop_Quality WHERE LOT_group = %s AND crop_id <> %s",
            (new_lot, existing["crop_id"])
        )
        if cur.fetchone():
            raise HTTPException(status_code=400, detail=f"LOT '{new_lot}' already belongs to a different crop!")

        cur.execute("UPDATE Crop_Quality SET LOT_group = %s WHERE inspection_id = %s", (new_lot, inspection_id))
        cur.execute(
            "INSERT INTO AuditLog (user_id, action, table_name, old_value, new_value) VALUES (%s, %s, %s, %s, %s)",
            (user["user_id"], "ASSIGN_LOT", "Crop_Quality",
             f"inspection_id={inspection_id}, lot={existing['LOT_group']}",
             f"inspection_id={inspection_id}, lot={new_lot}")
        )
        conn.commit()
        return {"message": f"Batch #{inspection_id} assigned to {new_lot}."}
    finally:
        cur.close()
        conn.close()

@app.post("/api/lots/bid")
def place_combined_lot_bid(data: LotBidRequest, user=Depends(get_current_user)):
    if user["role"] != "Buyer":
        raise HTTPException(status_code=403, detail="Only Buyers can place combined lot bids")
    if data.total_bid_amount <= 0:
        raise HTTPException(status_code=400, detail="Total combined bid must be positive")

    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("""
            SELECT crop_id, ROUND(SUM(verified_quantity), 2) AS total_qty
            FROM Crop_Quality
            WHERE LOT_group = %s
            GROUP BY crop_id
        """, (data.lot_group,))
        lot = cur.fetchone()
        if not lot or float(lot["total_qty"]) <= 0:
            raise HTTPException(status_code=404, detail="Aggregated lot not found")

        total_qty = float(lot["total_qty"])
        unit_bid = round(data.total_bid_amount / total_qty, 2)

        result = validate_and_insert_bid(
            cur,
            user,
            lot["crop_id"],
            unit_bid,
            lot_info={
                "lot_group": data.lot_group,
                "total_qty": total_qty,
                "total_bid_amount": data.total_bid_amount
            }
        )
        conn.commit()
        return result
    finally:
        cur.close()
        conn.close()

# ==========================================
# FEATURE 8 (Member 3): Supply, Demand & Price Reports
# ==========================================
@app.get("/api/reports/market")
def get_market_report(category: str = "", user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT DISTINCT category FROM Crop_Category ORDER BY category")
        categories = [row["category"] for row in cur.fetchall()]

        params = []
        where_sql = ""
        if category and category != "All":
            where_sql = "WHERE c.category = %s"
            params.append(category)

        cur.execute(f"""
            SELECT c.crop_id,
                   c.crop_name,
                   c.category,
                   c.unit,
                   COALESCE(q.batch_count, 0) AS verified_batches,
                   ROUND(COALESCE(q.total_supply, 0), 2) AS total_supply,
                   COALESCE(q.lot_count, 0) AS active_lots,
                   COALESCE(b.total_bids, 0) AS total_bids,
                   COALESCE(b.unique_buyers, 0) AS unique_buyers,
                   COALESCE(b.flagged_bids, 0) AS flagged_bids,
                   ROUND(COALESCE(r.reference_price, 0), 2) AS reference_price,
                   ROUND(COALESCE(b.avg_bid, 0), 2) AS avg_bid_price,
                   ROUND(COALESCE(b.min_bid, 0), 2) AS min_bid_price,
                   ROUND(COALESCE(b.max_bid, 0), 2) AS max_bid_price,
                   ROUND(COALESCE(b.max_bid - b.min_bid, 0), 2) AS price_spread,
                   ROUND(COALESCE(q.total_supply, 0) * COALESCE(b.max_bid, r.reference_price, 0), 2) AS estimated_value
            FROM Crop_Category c
            LEFT JOIN Bid_Rules r
                   ON c.crop_id = r.crop_id AND r.is_active = TRUE
            LEFT JOIN (
                SELECT crop_id,
                       COUNT(*) AS batch_count,
                       SUM(verified_quantity) AS total_supply,
                       COUNT(DISTINCT NULLIF(TRIM(LOT_group), '')) AS lot_count
                FROM Crop_Quality
                GROUP BY crop_id
            ) q ON c.crop_id = q.crop_id
            LEFT JOIN (
                SELECT crop_id,
                       COUNT(*) AS total_bids,
                       COUNT(DISTINCT buyer_id) AS unique_buyers,
                       SUM(CASE WHEN is_flagged = TRUE THEN 1 ELSE 0 END) AS flagged_bids,
                       AVG(bid_amount) AS avg_bid,
                       MIN(bid_amount) AS min_bid,
                       MAX(bid_amount) AS max_bid
                FROM Bid
                GROUP BY crop_id
            ) b ON c.crop_id = b.crop_id
            {where_sql}
            ORDER BY c.crop_id
        """, tuple(params))
        crop_report = cur.fetchall()

        for row in crop_report:
            bids_cnt = int(row["total_bids"])
            if bids_cnt >= 4:
                row["demand_level"] = "High"
            elif bids_cnt >= 2:
                row["demand_level"] = "Medium"
            elif bids_cnt == 1:
                row["demand_level"] = "Low"
            else:
                row["demand_level"] = "No Demand"

        cur.execute("""
            SELECT c.category,
                   COUNT(DISTINCT c.crop_id) AS crop_count,
                   ROUND(COALESCE(SUM(q.total_supply), 0), 2) AS total_supply,
                   COALESCE(SUM(b.total_bids), 0) AS total_bids,
                   ROUND(COALESCE(AVG(b.avg_bid), 0), 2) AS avg_bid_price,
                   ROUND(COALESCE(SUM(COALESCE(q.total_supply, 0) * COALESCE(b.max_bid, r.reference_price, 0)), 0), 2) AS estimated_value
            FROM Crop_Category c
            LEFT JOIN Bid_Rules r
                   ON c.crop_id = r.crop_id AND r.is_active = TRUE
            LEFT JOIN (
                SELECT crop_id, SUM(verified_quantity) AS total_supply
                FROM Crop_Quality
                GROUP BY crop_id
            ) q ON c.crop_id = q.crop_id
            LEFT JOIN (
                SELECT crop_id, COUNT(*) AS total_bids, AVG(bid_amount) AS avg_bid, MAX(bid_amount) AS max_bid
                FROM Bid
                GROUP BY crop_id
            ) b ON c.crop_id = b.crop_id
            GROUP BY c.category
            ORDER BY estimated_value DESC
        """)
        category_summary = cur.fetchall()

        cur.execute("""
            SELECT COALESCE(SUM(CASE WHEN status = 'Paid' THEN agreed_amount ELSE 0 END), 0) AS paid_total,
                   COALESCE(SUM(CASE WHEN status <> 'Paid' THEN agreed_amount ELSE 0 END), 0) AS pending_total
            FROM Payment
        """)
        pay = cur.fetchone()

        summary = {
            "total_crops": len(crop_report),
            "total_supply": round(sum(float(r["total_supply"]) for r in crop_report), 2),
            "total_bids": sum(int(r["total_bids"]) for r in crop_report),
            "flagged_bids": sum(int(r["flagged_bids"]) for r in crop_report),
            "estimated_market_value": round(sum(float(r["estimated_value"]) for r in crop_report), 2),
            "paid_payments": round(float(pay["paid_total"]), 2),
            "pending_payments": round(float(pay["pending_total"]), 2)
        }

        return {
            "categories": categories,
            "summary": summary,
            "crop_report": crop_report,
            "category_summary": category_summary
        }
    finally:
        cur.close()
        conn.close()

app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")