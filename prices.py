"""Member 2: price comparison and daily price history."""
from fastapi import Depends


def register(app, get_db, get_current_user):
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
