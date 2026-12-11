DROP DATABASE IF EXISTS agribid_db;
CREATE DATABASE agribid_db;
USE agribid_db;

-- 1. User (Supertype)
CREATE TABLE `User` (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(120) NOT NULL UNIQUE,
    phone VARCHAR(20) NOT NULL,
    password VARCHAR(255) NOT NULL
);

-- 2. Transport_Provider
CREATE TABLE Transport_Provider (
    License_Number VARCHAR(50) PRIMARY KEY,
    Provider_Name VARCHAR(100) NOT NULL,
    Unit_price DECIMAL(10, 2) NOT NULL,
    Contact_Number VARCHAR(20) NOT NULL,
    Address VARCHAR(255) NOT NULL,
    Operative_Zone VARCHAR(100) NOT NULL
);

-- 3. Buyer (Subtype of User)
CREATE TABLE Buyer (
    user_id INT PRIMARY KEY,
    business_name VARCHAR(120) NOT NULL,
    trade_license_number VARCHAR(60) NOT NULL UNIQUE,
    verification_status VARCHAR(30) DEFAULT 'Verified',
    transport_license_number VARCHAR(50) NULL,
    FOREIGN KEY (user_id) REFERENCES `User`(user_id) ON DELETE CASCADE,
    FOREIGN KEY (transport_license_number) REFERENCES Transport_Provider(License_Number) ON DELETE SET NULL
);

-- 4. UNO (Subtype of User)
CREATE TABLE UNO (
    user_id INT PRIMARY KEY,
    area VARCHAR(100) NOT NULL,
    winner_buyer_id INT NULL,
    FOREIGN KEY (user_id) REFERENCES `User`(user_id) ON DELETE CASCADE,
    FOREIGN KEY (winner_buyer_id) REFERENCES Buyer(user_id) ON DELETE SET NULL
);

-- 5. Krishi_Officer (Subtype of User)
CREATE TABLE Krishi_Officer (
    user_id INT PRIMARY KEY,
    area VARCHAR(100) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES `User`(user_id) ON DELETE CASCADE
);

-- 6. AuditLog
CREATE TABLE AuditLog (
    log_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    action VARCHAR(100) NOT NULL,
    table_name VARCHAR(60) NOT NULL,
    old_value TEXT NULL,
    new_value TEXT NULL,
    logged_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES `User`(user_id) ON DELETE CASCADE
);

-- 7. Crop_Category
CREATE TABLE Crop_Category (
    crop_id INT AUTO_INCREMENT PRIMARY KEY,
    uno_id INT NOT NULL,
    crop_name VARCHAR(100) NOT NULL,
    category VARCHAR(60) NOT NULL,
    unit VARCHAR(20) NOT NULL,
    FOREIGN KEY (uno_id) REFERENCES UNO(user_id)
);

-- 8. Crop_Quality
CREATE TABLE Crop_Quality (
    inspection_id INT AUTO_INCREMENT PRIMARY KEY,
    officer_id INT NOT NULL,
    crop_id INT NOT NULL,
    inspection_date DATE NOT NULL,
    verified_quantity DECIMAL(10, 2) NOT NULL,
    verified_grade VARCHAR(20) NOT NULL,
    remarks VARCHAR(255) NULL,
    LOT_group VARCHAR(50) NULL,
    FOREIGN KEY (officer_id) REFERENCES Krishi_Officer(user_id),
    FOREIGN KEY (crop_id) REFERENCES Crop_Category(crop_id)
);

-- 9. Bid_Rules
CREATE TABLE Bid_Rules (
    rule_id INT AUTO_INCREMENT PRIMARY KEY,
    crop_id INT NOT NULL,
    uno_id INT NOT NULL,
    min_bid_increment DECIMAL(10, 2) NOT NULL,
    max_bidding_duration INT NOT NULL,
    min_price_percent DECIMAL(5, 2) NOT NULL,
    max_price_percent DECIMAL(5, 2) NOT NULL,
    reference_price DECIMAL(10, 2) NOT NULL,
    effective_date DATE NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    FOREIGN KEY (crop_id) REFERENCES Crop_Category(crop_id),
    FOREIGN KEY (uno_id) REFERENCES UNO(user_id)
);

-- 10. Bid
CREATE TABLE Bid (
    bid_id INT AUTO_INCREMENT PRIMARY KEY,
    buyer_id INT NOT NULL,
    crop_id INT NOT NULL,
    uno_id INT NULL,
    bid_amount DECIMAL(10, 2) NOT NULL,
    bid_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    is_flagged BOOLEAN DEFAULT FALSE,
    flag_reason VARCHAR(255) NULL,
    FOREIGN KEY (buyer_id) REFERENCES Buyer(user_id),
    FOREIGN KEY (crop_id) REFERENCES Crop_Category(crop_id),
    FOREIGN KEY (uno_id) REFERENCES UNO(user_id)
);

-- 11. Payment
CREATE TABLE Payment (
    transaction_id INT AUTO_INCREMENT PRIMARY KEY,
    buyer_id INT NOT NULL,
    uno_id INT NOT NULL,
    agreed_amount DECIMAL(12, 2) NOT NULL,
    confirmed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(30) DEFAULT 'Pending',
    verified_time_and_date DATETIME NULL,
    FOREIGN KEY (buyer_id) REFERENCES Buyer(user_id),
    FOREIGN KEY (uno_id) REFERENCES UNO(user_id)
);

-- ==========================================
-- SAMPLE DATA (All passwords are: 123456)
-- ==========================================
INSERT INTO `User` (name, email, phone, password) VALUES
('Dr. Tariqul Islam', 'uno@agribid.gov.bd', '01711000001', SHA2('123456', 256)),
('Kamrul Hasan', 'officer@agribid.gov.bd', '01711000002', SHA2('123456', 256)),
('Rahman Agro Traders', 'buyer1@agribid.com', '01711000003', SHA2('123456', 256)),
('Bengal Wholesale Ltd', 'buyer2@agribid.com', '01711000004', SHA2('123456', 256));

INSERT INTO Transport_Provider VALUES
('TR-DHK-101', 'Padma Freight', 15.50, '01811000010', 'Savar, Dhaka', 'Dhaka Division'),
('TR-BOG-202', 'North Bengal Cargo', 12.00, '01811000020', 'Bogura Sadar', 'Rajshahi Division');

INSERT INTO Buyer (user_id, business_name, trade_license_number, verification_status, transport_license_number) VALUES
(3, 'Rahman Agro Traders', 'TL-2026-001', 'Verified', 'TR-DHK-101'),
(4, 'Bengal Wholesale Ltd', 'TL-2026-002', 'Verified', 'TR-BOG-202');

INSERT INTO UNO (user_id, area, winner_buyer_id) VALUES
(1, 'Savar Upazila', 3);

INSERT INTO Krishi_Officer (user_id, area) VALUES
(2, 'Savar Union 1');

INSERT INTO Crop_Category (uno_id, crop_name, category, unit) VALUES
(1, 'Miniket Rice', 'Grain', 'kg'),
(1, 'Munshiganj Potato', 'Vegetable', 'kg'),
(1, 'Pabna Onion', 'Spice', 'kg')
(1, 'Bogura Red Chili', 'Spice', 'kg')
;

INSERT INTO Crop_Quality (officer_id, crop_id, inspection_date, verified_quantity, verified_grade, remarks, LOT_group) VALUES
(2, 1, '2026-12-08', 500.00, 'Grade A', 'Low moisture, clean grain', 'LOT-RICE-01'),
(2, 1, '2026-12-09', 300.00, 'Grade A', 'Verified fresh stock', 'LOT-RICE-01'),
(2, 2, '2026-12-09', 800.00, 'Grade B', 'Good size, minor soil', 'LOT-POT-01'),
(2, 3, '2026-12-09', 400.00, 'Grade A', 'Dry bulb, export quality', 'LOT-ONI-01');

INSERT INTO Bid_Rules (crop_id, uno_id, min_bid_increment, max_bidding_duration, min_price_percent, max_price_percent, reference_price, effective_date, is_active) VALUES
(1, 1, 2.00, 48, 90.00, 120.00, 70.00, 'CURDATE()', TRUE),
(2, 1, 1.50, 48, 85.00, 115.00, 40.00, 'CURDATE()', TRUE),
(3, 1, 3.00, 24, 90.00, 125.00, 95.00, 'CURDATE()', TRUE)
(4, 1, 5.00, 48, 90.00, 120.00, 180.00,'CURDATE()', TRUE);

INSERT INTO Bid (buyer_id, crop_id, uno_id, bid_amount, is_flagged, flag_reason) VALUES
(3, 1, 1, 68.00, FALSE, NULL),
(4, 1, 1, 72.00, FALSE, NULL),
(3, 2, 1, 38.00, FALSE, NULL),
(4, 3, 1, 100.00, FALSE, NULL);

INSERT INTO Payment (buyer_id, uno_id, agreed_amount, status, verified_time_and_date) VALUES
(3, 1, 36000.00, 'Paid', '2026-12-09 15:30:00'),
(4, 1, 40000.00, 'Pending', NULL);