
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from shared import get_db, get_current_user

router = APIRouter()


class RuleRequest(BaseModel):
    crop_id: int
    min_bid_increment: float
    max_bidding_duration: int
    min_price: float
    max_price: float


@router.post("/api/rules")
def set_bid_rule(data: RuleRequest, user=Depends(get_current_user)):

    if user["role"] != "UNO":
        raise HTTPException(status_code=403, detail="Only UNO can set bidding rules")

    if data.min_price >= data.max_price:
        raise HTTPException(
            status_code=400,
            detail="Minimum price must be lower than maximum price."
        )

    conn = get_db()
    cur = conn.cursor()

    try:
        cur.execute(
            "SELECT crop_id FROM Crop_Category WHERE crop_id = %s",
            (data.crop_id,)
        )

        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Crop not found")

        cur.execute(
            "UPDATE Bid_Rules SET is_active = FALSE WHERE crop_id = %s",
            (data.crop_id,)
        )

        cur.execute("""
            INSERT INTO Bid_Rules
                (crop_id, uno_id, min_bid_increment, max_bidding_duration,
                 min_price, max_price, effective_date, is_active)
            VALUES (%s, %s, %s, %s, %s, %s, NOW(), TRUE)
        """, (
            data.crop_id,
            user["user_id"],
            data.min_bid_increment,
            data.max_bidding_duration,
            data.min_price,
            data.max_price
        ))

        cur.execute(
            """
            INSERT INTO AuditLog
                (user_id, action, table_name, new_value)
            VALUES (%s, %s, %s, %s)
            """,
            (
                user["user_id"],
                "SET_RULE",
                "Bid_Rules",
                f"crop_id={data.crop_id}, min_price={data.min_price}, "
                f"max_price={data.max_price}, increment={data.min_bid_increment}, "
                f"duration={data.max_bidding_duration}"
            )
        )

        conn.commit()

        return {"message": "New UNO bidding rule saved and activated!"}

    finally:
        cur.close()
        conn.close()
