"""Feature 7. Prices are BDT per kg. Each reopening creates a new auction."""
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

class AssignLot(BaseModel):
    lot_group: str = Field(min_length=1, max_length=50)

class OpenLot(AssignLot):
    base: Decimal = Field(ge=0.03, le=99999999, decimal_places=2)
    minutes: int = Field(ge=1, le=10080)
    recovered: bool = False

class PlaceLotBid(BaseModel):
    auction_id: int
    price: Decimal = Field(gt=0, le=9999999999, decimal_places=2)

def money(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

def status(lot):
    if lot["highest"] == lot["max_price"]:
        return "Completed"
    if not lot["expired"]:
        return "In progress"
    return "Unsold" if lot["highest"] is None else "Completed"

def next_price(lot):
    if lot["highest"] is None:
        return lot["min_price"]
    # If less than one taka remains, allow the exact maximum.
    return min(lot["highest"] + 1, lot["max_price"])

# Prevent a batch change while another request opens a lot.
def lock_groups(cur):
    cur.execute("SELECT crop_id FROM Crop_Category ORDER BY crop_id FOR UPDATE")
    cur.fetchall()

def check_group(cur, name, crop_id, grade, old=None):
    if not name or name == "-" or len(name) > 50:
        raise HTTPException(400, "Enter a valid lot name.")
    cur.execute("SELECT auction_id FROM Lot_Auction WHERE lot_group IN (%s,%s) LIMIT 1", (name, old))
    if cur.fetchone():
        raise HTTPException(409, "Batches are fixed once an auction opens.")
    cur.execute("""SELECT inspection_id FROM Crop_Quality
                   WHERE LOT_group=%s AND (crop_id<>%s OR verified_grade<>%s) LIMIT 1""",
                (name, crop_id, grade))
    if cur.fetchone():
        raise HTTPException(400, "Use the same crop and grade in one lot.")

def guard_inspection(cur, data):
    if data.lot_group.strip():
        lock_groups(cur)
        check_group(cur, data.lot_group.strip(), data.crop_id, data.verified_grade.strip())

def register(app, get_db, get_current_user):
    # Each request commits all its changes together, or rolls them back on failure.
    @contextmanager
    def database():
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.close()

    def audit(cur, user, action, table, note, old=None):
        cur.execute("""INSERT INTO AuditLog (user_id,action,table_name,new_value,old_value)
                       VALUES (%s,%s,%s,%s,%s)""", (user["user_id"], action, table, note, old))

    # 1. Assign a verified batch.
    @app.patch("/api/inspections/{inspection_id}/lot")
    def assign(inspection_id: int, data: AssignLot, user=Depends(get_current_user)):
        if user["role"] not in ("UNO", "Krishi Officer"):
            raise HTTPException(403, "Only officers and UNO can assign lots.")
        name = data.lot_group.strip()
        with database() as cur:
            lock_groups(cur)
            cur.execute("SELECT * FROM Crop_Quality WHERE inspection_id=%s", (inspection_id,))
            batch = cur.fetchone()
            if not batch:
                raise HTTPException(404, "Batch not found.")
            old = batch["LOT_group"]
            check_group(cur, name, batch["crop_id"], batch["verified_grade"], old)
            cur.execute("UPDATE Crop_Quality SET LOT_group=%s WHERE inspection_id=%s", (name, inspection_id))
            audit(cur, user, "ASSIGN_LOT", "Crop_Quality", f"Batch {inspection_id}: {name}", f"Batch {inspection_id}: {old}")
        return {"message": f"Batch {inspection_id} assigned to {name}."}

    # 2. Sum the batches, then attach the newest auction for each group.
    def read_lots(cur):
        cur.execute("""SELECT q.LOT_group AS lot_group, SUM(q.verified_quantity) AS quantity,
                              MIN(q.crop_id) AS crop_id, MIN(q.verified_grade) AS grade,
                              MIN(c.crop_name) AS crop_name, MIN(c.unit) AS unit, MIN(c.uno_id) AS uno_id,
                              COUNT(DISTINCT q.crop_id) AS crops, COUNT(DISTINCT q.verified_grade) AS grades,
                              MIN(q.verified_quantity) AS smallest
                       FROM Crop_Quality q JOIN Crop_Category c ON q.crop_id=c.crop_id
                       WHERE TRIM(q.LOT_group) <> '' GROUP BY q.LOT_group""")
        lots = {row["lot_group"]: row for row in cur.fetchall()}
        for lot in lots.values():
            valid = lot["crops"] == lot["grades"] == 1 and lot["smallest"] > 0 and lot["unit"].strip().lower() == "kg"
            lot["status"] = "Ready" if valid else "Check batches"
        cur.execute("""SELECT a.*,
                      NOW() >= a.deadline AS expired,
                      TIMESTAMPDIFF(SECOND, NOW(), a.deadline) AS remaining_seconds,
                      u.name AS leader
                       FROM Lot_Auction a LEFT JOIN `User` u ON a.leader_id=u.user_id
                       WHERE a.auction_id IN (SELECT MAX(auction_id) FROM Lot_Auction GROUP BY lot_group)""")
        for row in cur.fetchall():
            lot = lots[row["lot_group"]]
            lot.update(row)
            lot["status"] = status(row)
            lot["next"] = next_price(row)
            lot["end_time"] = str(row["deadline"])
            if row["highest"] is not None:
                lot["total"] = money(row["highest"] * row["quantity"])
        return lots

    @app.get("/api/lots")
    def list_lots(user=Depends(get_current_user)):
        with database() as cur:
            rows = list(read_lots(cur).values())
            if user["role"] == "Buyer":
                rows = [r for r in rows if r.get("auction_id")]
            else:
                cur.execute("SELECT crop_id, MAX(bid_amount) AS price FROM Bid GROUP BY crop_id")
                prices = {r["crop_id"]: r["price"] for r in cur.fetchall()}
                for row in rows:
                    row["suggested"] = prices.get(row["crop_id"])
        def priority(row):
            if row["status"] == "Unsold" or (row.get("recovered") and row["status"] == "In progress"):
                return 0
            return 2 if row["status"] == "Completed" else 1
        return sorted(rows, key=priority)

    # 3. The UNO sets the base once. Store only the two limits.
    @app.post("/api/lots/open")
    def open_lot(data: OpenLot, user=Depends(get_current_user)):
        if user["role"] != "UNO":
            raise HTTPException(403, "Only UNO can open an auction.")
        name = data.lot_group.strip()
        with database() as cur:
            lock_groups(cur)
            lot = read_lots(cur).get(name)
            if not lot or lot["status"] not in ("Ready", "Unsold"):
                raise HTTPException(409, "Choose a ready or unsold lot.")
            if lot["uno_id"] != user["user_id"]:
                raise HTTPException(403, "This crop belongs to another UNO.")
            low = money(data.base * Decimal("0.80"))
            high = money(data.base * Decimal("1.20"))
            recovered = data.recovered or lot["status"] == "Unsold"
            cur.execute("""INSERT INTO Lot_Auction
                           (lot_group,crop_id,quantity,min_price,max_price,deadline,recovered)
                           VALUES (%s,%s,%s,%s,%s,DATE_ADD(NOW(),INTERVAL %s MINUTE),%s)""",
                        (name, lot["crop_id"], lot["quantity"], low, high, data.minutes, recovered))
            audit(cur, user, "OPEN_LOT", "Lot_Auction", f"Round {cur.lastrowid}, {name}, base {data.base}")
        return {"message": f"{name} opened at {low} to {high} BDT/kg."}

    # 4. Lock this round so two buyers can't both win.
    @app.post("/api/lots/bid")
    def place_bid(data: PlaceLotBid, user=Depends(get_current_user)):
        if user["role"] != "Buyer":
            raise HTTPException(403, "Only buyers can bid.")
        price = data.price
        with database() as cur:
            cur.execute("SELECT * FROM Lot_Auction WHERE auction_id=%s FOR UPDATE", (data.auction_id,))
            lot = cur.fetchone()
            if not lot:
                raise HTTPException(404, "Auction not found.")
            cur.execute("SELECT NOW() >= %s AS expired", (lot["deadline"],))
            lot["expired"] = cur.fetchone()["expired"]
            if status(lot) != "In progress":
                raise HTTPException(409, "Auction closed. Refresh the page.")
            if not next_price(lot) <= price <= lot["max_price"]:
                raise HTTPException(409, f'Enter {next_price(lot)} to {lot["max_price"]} BDT/kg.')
            cur.execute("INSERT INTO Lot_Bid (auction_id,buyer_id,price) VALUES (%s,%s,%s)",
                        (data.auction_id, user["user_id"], price))
            cur.execute("UPDATE Lot_Auction SET highest=%s, leader_id=%s WHERE auction_id=%s",
                        (price, user["user_id"], data.auction_id))
            total = money(price * lot["quantity"])
            audit(cur, user, "PLACE_LOT_BID", "Lot_Bid", f"Round {data.auction_id}, {price}/kg, total {total}")
        message = "You won!" if price == lot["max_price"] else "Bid accepted."
        return {"message": f"{message} Total BDT {total}", "total": total}

    # 5. Show only the last five prices for this round.
    @app.get("/api/lots/{auction_id}/history")
    def history(auction_id: int, user=Depends(get_current_user)):
        with database() as cur:
            cur.execute("""SELECT u.name AS buyer, b.price FROM Lot_Bid b
                           JOIN `User` u ON b.buyer_id=u.user_id
                           WHERE b.auction_id=%s ORDER BY b.bid_id DESC LIMIT 5""", (auction_id,))
            return cur.fetchall()
