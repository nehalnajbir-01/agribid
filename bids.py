from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from shared import get_db, get_current_user

router = APIRouter()


class BidRequest(BaseModel):
    crop_id: int
    # Allow non-positive values to reach the route so they can be logged.
    bid_amount: float = Field(allow_inf_nan=False)


def record_rejected_attempt(cur, user, crop_id, bid_amount, reason):
    # crop_id is nullable in Bid_Attempt. Use NULL if the crop does not exist,
    # because an invalid crop ID would violate its foreign key.
    cur.execute(
        "SELECT crop_id FROM Crop_Category WHERE crop_id = %s",
        (crop_id,)
    )
    crop = cur.fetchone()

    attempt_crop_id = crop["crop_id"] if crop else None

    cur.execute("""
        INSERT INTO Bid_Attempt
            (buyer_id, crop_id, attempted_amount, attempt_type,
             lot_group, status, reason, bid_id)
        VALUES (%s, %s, %s, 'Regular', NULL, 'Rejected', %s, NULL)
    """, (
        user["user_id"],
        attempt_crop_id,
        bid_amount,
        reason
    ))


def reject_bid(cur, user, crop_id, bid_amount, reason):
    record_rejected_attempt(
        cur, user, crop_id, bid_amount, reason
    )

    raise HTTPException(status_code=400, detail=reason)


def validate_and_insert_bid(cur, user, crop_id: int, bid_amount: float):

    # Check that the crop exists first.
    cur.execute("""
        SELECT crop_id
        FROM Crop_Category
        WHERE crop_id = %s
    """, (crop_id,))

    if not cur.fetchone():
        reject_bid(
            cur, user, crop_id, bid_amount,
            "Bid rejected: invalid crop ID"
        )

    if bid_amount <= 0:
        reject_bid(
            cur, user, crop_id, bid_amount,
            "Bid rejected: bid amount must be greater than zero"
        )

    # Only the latest approved inspection unlocks bidding.
    cur.execute("""
        SELECT inspection_status
        FROM Crop_Quality
        WHERE crop_id = %s
        ORDER BY inspection_id DESC
        LIMIT 1
    """, (crop_id,))

    inspection = cur.fetchone()

    if not inspection or inspection["inspection_status"] != "Approved":
        reject_bid(
            cur, user, crop_id, bid_amount,
            "Bid rejected: crop has not passed its latest inspection"
        )

    # Get the active bidding rule.
    cur.execute("""
        SELECT *,
               (NOW() > DATE_ADD(effective_date, INTERVAL max_bidding_duration HOUR)) AS is_expired
        FROM Bid_Rules
        WHERE crop_id = %s AND is_active = TRUE
        ORDER BY rule_id DESC
        LIMIT 1
    """, (crop_id,))

    rule = cur.fetchone()

    if not rule:
        reject_bid(
            cur, user, crop_id, bid_amount,
            "No active UNO bidding rule found for this crop"
        )

    if rule["is_expired"]:
        reject_bid(
            cur, user, crop_id, bid_amount,
            "Bid rejected: bidding deadline has passed!"
        )

    min_allowed = float(rule["min_price"])
    max_allowed = float(rule["max_price"])
    min_inc = float(rule["min_bid_increment"])

    if bid_amount < min_allowed or bid_amount > max_allowed:
        reject_bid(
            cur, user, crop_id, bid_amount,
            f"Bid must be between {min_allowed:.2f} and {max_allowed:.2f}"
        )

    # Check the current highest bid.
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
        reject_bid(
            cur, user, crop_id, bid_amount,
            f"Minimum next unit bid is {highest + min_inc:.2f}"
        )

    # Preserve suspicious-bid auto-flagging.
    reasons = []

    if highest > 0 and min_inc > 0 and (bid_amount - highest) >= round(min_inc * 3, 2):
        reasons.append(
            f"Abrupt price jump (+{bid_amount - highest:.2f}, >= 3x min increment)"
        )

    if top_buyer_id == user["user_id"]:
        reasons.append("Consecutive self-bidding by same buyer")

    cur.execute("""
        SELECT COUNT(*) AS recent_count
        FROM Bid
        WHERE buyer_id = %s
          AND crop_id = %s
          AND bid_time >= DATE_SUB(NOW(), INTERVAL 10 MINUTE)
    """, (user["user_id"], crop_id))

    if cur.fetchone()["recent_count"] >= 2:
        reasons.append("Rapid bidding (3+ bids within 10 minutes)")

    is_flagged = bool(reasons)
    flag_reason = "; ".join(reasons) if is_flagged else None

    # Insert the actual bid.
    cur.execute("""
        INSERT INTO Bid
            (buyer_id, crop_id, uno_id, bid_amount, is_flagged, flag_reason)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (
        user["user_id"],
        crop_id,
        rule["uno_id"],
        bid_amount,
        is_flagged,
        flag_reason
    ))

    bid_id = cur.lastrowid

    # Record the attempt separately.
    attempt_status = "Flagged" if is_flagged else "Accepted"

    cur.execute("""
        INSERT INTO Bid_Attempt
            (buyer_id, crop_id, attempted_amount, attempt_type,
             lot_group, status, reason, bid_id)
        VALUES (%s, %s, %s, 'Regular', NULL, %s, %s, %s)
    """, (
        user["user_id"],
        crop_id,
        bid_amount,
        attempt_status,
        flag_reason,
        bid_id
    ))

    # Existing audit logging.
    audit_note = f"crop_id={crop_id}, amount={bid_amount:.2f}"

    if is_flagged:
        audit_note += f" [AUTO-FLAGGED: {flag_reason}]"

    cur.execute("""
        INSERT INTO AuditLog (user_id, action, table_name, new_value)
        VALUES (%s, %s, %s, %s)
    """, (
        user["user_id"],
        "PLACE_BID",
        "Bid",
        audit_note
    ))

    if is_flagged:
        return {
            "message": f"Bid of {bid_amount:.2f} recorded, but AUTO-FLAGGED for UNO review: {flag_reason}",
            "is_flagged": True
        }

    return {
        "message": f"Bid of {bid_amount:.2f} accepted!",
        "is_flagged": False
    }


@router.post("/api/bids")
def place_bid(data: BidRequest, user=Depends(get_current_user)):

    if user["role"] != "Buyer":
        raise HTTPException(
            status_code=403,
            detail="Only Buyers can place bids"
        )

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        result = validate_and_insert_bid(
            cur,
            user,
            data.crop_id,
            data.bid_amount
        )

        conn.commit()
        return result

    except HTTPException:
        # Commit the rejected attempt before returning HTTP 400.
        conn.commit()
        raise

    except Exception:
        conn.rollback()
        raise

    finally:
        cur.close()
        conn.close()


@router.get("/api/bids")
def list_bids(
    flagged_only: bool = False,
    crop_id: int = None,
    user=Depends(get_current_user)
):

    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        conditions = []
        params = []

        if flagged_only:
            conditions.append("b.is_flagged = TRUE")

        if crop_id is not None:
            conditions.append("b.crop_id = %s")
            params.append(crop_id)

        where_clause = (
            "WHERE " + " AND ".join(conditions)
            if conditions else ""
        )

        cur.execute(f"""
            SELECT b.bid_id, b.crop_id, c.crop_name, c.unit,
                   u.name AS buyer_name,
                   b.bid_amount,
                   DATE_FORMAT(b.bid_time, '%Y-%m-%d %H:%i:%s') AS bid_time,
                   b.is_flagged,
                   COALESCE(b.flag_reason, '-') AS flag_reason
            FROM Bid b
            JOIN Crop_Category c ON b.crop_id = c.crop_id
            JOIN `User` u ON b.buyer_id = u.user_id
            {where_clause}
            ORDER BY b.bid_time DESC, b.bid_id DESC
        """, tuple(params))

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()

