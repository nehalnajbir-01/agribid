
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from shared import get_db, get_current_user


router = APIRouter()


class InspectionRequest(BaseModel):
    crop_id: int
    verified_quantity: float = Field(gt=0)
    verified_grade: str
    harvest_date: Optional[date] = None
    inspection_status: str = "Pending"
    lot_group: str = ""
    remarks: str = ""


@router.get("/api/inspections")
def get_inspections(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute("""
            SELECT
                q.inspection_id,
                q.crop_id,
                c.crop_name,
                c.unit,
                u.name AS officer_name,
                DATE_FORMAT(q.inspection_date, '%Y-%m-%d') AS inspection_date,
                DATE_FORMAT(q.harvest_date, '%Y-%m-%d') AS harvest_date,
                q.verified_quantity,
                q.verified_grade,
                q.inspection_status,
                COALESCE(q.LOT_group, '-') AS lot_group,
                COALESCE(q.remarks, '-') AS remarks
            FROM Crop_Quality q
            JOIN Crop_Category c
                ON q.crop_id = c.crop_id
            JOIN `User` u
                ON q.officer_id = u.user_id
            ORDER BY q.inspection_id DESC
        """)

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()


@router.post("/api/inspections")
def verify_crop(data: InspectionRequest, user=Depends(get_current_user)):

    if user["role"] != "Krishi Officer":
        raise HTTPException(
            status_code=403,
            detail="Only a Krishi Officer can verify crop quality"
        )

    if not data.verified_grade.strip():
        raise HTTPException(
            status_code=400,
            detail="Verified grade is required"
        )

    if data.inspection_status not in ("Pending", "Approved", "Rejected"):
        raise HTTPException(
            status_code=400,
            detail="Inspection status must be Pending, Approved, or Rejected"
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

        cur.execute("""
            INSERT INTO Crop_Quality (
                officer_id,
                crop_id,
                inspection_date,
                harvest_date,
                verified_quantity,
                verified_grade,
                inspection_status,
                remarks,
                LOT_group
            )
            VALUES (%s, %s, CURDATE(), %s, %s, %s, %s, %s, %s)
        """, (
            user["user_id"],
            data.crop_id,
            data.harvest_date,
            data.verified_quantity,
            data.verified_grade.strip(),
            data.inspection_status,
            data.remarks.strip() or None,
            data.lot_group.strip() or None
        ))

        inspection_id = cur.lastrowid

        cur.execute("""
            INSERT INTO AuditLog (
                user_id,
                action,
                table_name,
                new_value
            )
            VALUES (%s, %s, %s, %s)
        """, (
            user["user_id"],
            "INSPECT_CROP",
            "Crop_Quality",
            f"inspection_id={inspection_id}, "
            f"crop_id={data.crop_id}, "
            f"status={data.inspection_status}, "
            f"qty={data.verified_quantity}, "
            f"grade={data.verified_grade}"
        ))

        conn.commit()

        return {
            "message": f"Inspection record #{inspection_id} saved with status {data.inspection_status}.",
            "inspection_id": inspection_id
        }

    finally:
        cur.close()
        conn.close()


@router.get("/api/crops-with-rules")
def get_crops_with_rules(user=Depends(get_current_user)):
    conn = get_db()
    cur = conn.cursor(dictionary=True)

    try:
        cur.execute("""
            SELECT
                c.crop_id,
                c.crop_name,
                c.category,
                c.unit,
                r.rule_id,
                r.min_price,
                r.max_price,
                r.min_bid_increment,
                r.max_bidding_duration,
                r.min_price AS min_allowed_price,
                r.max_price AS max_allowed_price,

                DATE_FORMAT(
                    DATE_ADD(
                        r.effective_date,
                        INTERVAL r.max_bidding_duration HOUR
                    ),
                    '%Y-%m-%d %H:%i'
                ) AS deadline,

                (
                    NOW() > DATE_ADD(
                        r.effective_date,
                        INTERVAL r.max_bidding_duration HOUR
                    )
                ) AS is_expired,

                COALESCE(
                    (
                        SELECT MAX(b.bid_amount)
                        FROM Bid b
                        WHERE b.crop_id = c.crop_id
                    ),
                    0
                ) AS highest_bid,

                COALESCE(
                    (
                        SELECT SUM(q2.verified_quantity)
                        FROM Crop_Quality q2
                        WHERE q2.crop_id = c.crop_id
                          AND q2.inspection_status = 'Approved'
                    ),
                    0
                ) AS verified_quantity,

                latest.verified_grade,
                latest.inspection_status

            FROM Crop_Category c

            JOIN Bid_Rules r
                ON c.crop_id = r.crop_id
                AND r.is_active = TRUE

            JOIN Crop_Quality latest
                ON latest.inspection_id = (
                    SELECT MAX(q3.inspection_id)
                    FROM Crop_Quality q3
                    WHERE q3.crop_id = c.crop_id
                )
                AND latest.inspection_status = 'Approved'

            ORDER BY c.crop_id
        """)

        return cur.fetchall()

    finally:
        cur.close()
        conn.close()
