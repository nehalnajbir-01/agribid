from fastapi import Depends, HTTPException


# Determine demand based on the number of bids
def get_demand(total_bids):

    if total_bids == 0:
        return "No Demand"

    elif total_bids <= 2:
        return "Low"

    elif total_bids <= 5:
        return "Medium"

    else:
        return "High"


# Get all crop names and units
def get_crops(cur):

    cur.execute("""
        SELECT crop_id, crop_name, unit
        FROM Crop_Category
        ORDER BY crop_id
    """)

    return cur.fetchall()


# Calculate total verified supply for each crop
def get_supply(cur):

    cur.execute("""
        SELECT crop_id,
               SUM(verified_quantity) AS total_supply
        FROM Crop_Quality
        GROUP BY crop_id
    """)

    return cur.fetchall()


# Calculate bidding statistics for each crop
def get_bid_stats(cur):

    cur.execute("""
        SELECT crop_id,
               COUNT(*) AS total_bids,
               ROUND(AVG(bid_amount), 2) AS avg_bid,
               MAX(bid_amount) AS highest_bid
        FROM Bid
        GROUP BY crop_id
    """)

    return cur.fetchall()


# Register the market report API
def register(app, get_db, get_current_user):

    @app.get("/api/reports/market")
    def get_market_report(user=Depends(get_current_user)):

        if user["role"] != "UNO":
            raise HTTPException(
                status_code=403,
                detail="Only UNO can access reports."
            )

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        try:

            crops = get_crops(cur)
            supplies = get_supply(cur)
            bids = get_bid_stats(cur)

            # Store supply information by crop ID
            supply_data = {}

            for row in supplies:
                supply_data[row["crop_id"]] = row["total_supply"]

            # Store bidding information by crop ID
            bid_data = {}

            for row in bids:
                bid_data[row["crop_id"]] = row

            # Combine all information into one report
            for crop in crops:

                crop_id = crop["crop_id"]

                crop["total_supply"] = supply_data.get(crop_id, 0)

                bid = bid_data.get(crop_id, {})

                crop["total_bids"] = bid.get("total_bids", 0)
                crop["avg_bid"] = bid.get("avg_bid")
                crop["highest_bid"] = bid.get("highest_bid")

                crop["demand"] = get_demand(crop["total_bids"])

            return crops

        finally:
            cur.close()
            conn.close()