"""Member 2: automatic flagging, bid review and UNO decisions."""
from fastapi import Depends, HTTPException
from pydantic import BaseModel


def check_bid(cur, user, crop_id, bid_amount, highest, min_inc):
    """Return the two values main.py stores in Bid before it commits."""
    reasons = []

    # Condition 1: Sudden price jump
    increase = bid_amount - highest
    jump_limit = round(min_inc * 3, 2)

    if highest > 0 and min_inc > 0 and increase >= jump_limit:
        reasons.append(f"Abrupt price jump (+{increase:.2f}, >= 3x min increment)")

    # Condition 2: Rapid bidding
    cur.execute("""
        SELECT COUNT(*) AS recent_count
        FROM Bid
        WHERE buyer_id = %s
          AND crop_id = %s
          AND bid_time >= NOW() - INTERVAL 10 MINUTE
    """, (user["user_id"], crop_id))

    # The incoming bid has not yet been inserted. Two earlier bids make this the third.
    recent_count = cur.fetchone()["recent_count"]

    if recent_count >= 2:
        reasons.append("Rapid bidding (3+ bids within 10 minutes)")

    # Set flag status
    is_flagged = False
    flag_reason = None

    # An empty list is false. Join all reasons into one text column.
    if reasons:
        is_flagged = True
        flag_reason = "; ".join(reasons)
    return is_flagged, flag_reason


class FlagUpdateRequest(BaseModel):
    is_flagged: bool
    flag_reason: str = ""


def register(app, get_db, get_current_user):
    @app.get("/api/bids")
    def list_bids(flagged_only: bool = False, user=Depends(get_current_user)):
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        try:
            # The query parameter selects one of two fixed SQL fragments.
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
            # Read the old values before changing them so the log can show both states.
            cur.execute("SELECT bid_id, is_flagged, flag_reason FROM Bid WHERE bid_id = %s", (bid_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Bid not found")

            # Blank reason gets a default when flagging. Clearing stores SQL NULL.
            reason = (data.flag_reason.strip() or "Manually flagged by UNO") if data.is_flagged else None
            cur.execute(
                "UPDATE Bid SET is_flagged = %s, flag_reason = %s WHERE bid_id = %s",
                (data.is_flagged, reason, bid_id)
            )
            #Saving the old and new values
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
            # Save the update and the audit entry together.
            conn.commit()
            return {"message": f"Bid #{bid_id} {'flagged' if data.is_flagged else 'cleared'} successfully."}
        finally:
            cur.close()
            conn.close()
