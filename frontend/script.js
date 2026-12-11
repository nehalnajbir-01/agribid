let currentUser = null;
let loadedLots = [];

async function checkSession() {
  const res = await fetch("/api/me");
  if (res.ok) {
    currentUser = await res.json();
    document.getElementById("loginBox").classList.add("hidden");
    document.getElementById("dashboardBox").classList.remove("hidden");
    document.getElementById("userInfo").innerText = `${currentUser.name} — Role: ${currentUser.role}`;
    renderDashboard();
  } else {
    currentUser = null;
    document.getElementById("dashboardBox").classList.add("hidden");
    document.getElementById("loginBox").classList.remove("hidden");
  }
}

async function login() {
  const email = document.getElementById("email").value;
  const password = document.getElementById("password").value;

  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password })
  });

  const data = await res.json();
  if (res.ok) {
    document.getElementById("msg").innerText = "";
    checkSession();
  } else {
    document.getElementById("msg").innerText = data.detail;
  }
}

async function logout() {
  await fetch("/api/logout", { method: "POST" });
  checkSession();
}

// ==========================================
// DASHBOARD: Features 1, 2, 4, 5 & 7
// ==========================================
async function renderDashboard() {
  const panel = document.getElementById("rolePanel");
  panel.innerHTML = `
    <div class="section">
      <h3>Active Crops, Verification Status & UNO Rules</h3>
      <table id="cropsTable"></table>
    </div>
    <div id="actionSection" class="section"></div>
    <div class="section">
      <h3>Feature 7: Crop Lot Aggregation & Combined Bidding</h3>
      <table id="lotsTable"></table>
      <div id="lotBidSection"></div>
    </div>
    <div class="section">
      <h3>Feature 5: Suspicious Bid Flagging & Review</h3>
      <label>
        <input type="checkbox" id="flaggedOnlyCheck" onchange="loadBidsMonitor()">
        Show Flagged Bids Only
      </label>
      <span id="flagSummary" style="margin-left: 12px;"></span>
      <p id="flagMsg"></p>
      <table id="bidsMonitorTable"></table>
    </div>
    <div class="section">
      <h3>Feature 2: Krishi Officer Verification Records</h3>
      <p id="lotAssignMsg"></p>
      <table id="inspectionsTable"></table>
    </div>
    <div class="section">
      <h3>Feature 4: Historical Price Comparison</h3>
      <table id="priceCompTable"></table>
      <label for="historyCropSelect"><b>View Price Timeline for:</b></label>
      <select id="historyCropSelect" onchange="loadCropTimeline()"></select>
      <h4>Daily Historical Bid Prices</h4>
      <table id="dailyBidsTable"></table>
      <h4>UNO Reference Price History</h4>
      <table id="ruleHistoryTable"></table>
    </div>
  `;

  await loadCropsAndActions();
  await loadLots();
  await loadBidsMonitor();
  await loadInspections();
  await loadPriceComparison();
}

async function loadCropsAndActions() {
  const res = await fetch("/api/crops-with-rules");
  const crops = await res.json();

  let rows = `
    <tr>
      <th>Crop</th>
      <th>Verification Gate</th>
      <th>Ref Price</th>
      <th>Allowed Range</th>
      <th>Min Inc</th>
      <th>Highest Bid</th>
      <th>Status</th>
    </tr>
  `;
  let options = "";

  crops.forEach(c => {
    const isVerified = Number(c.verified_quantity) > 0;
    const gateText = isVerified
      ? `<span class="ok">Verified (${c.verified_quantity} ${c.unit}, ${c.verified_grade})</span>`
      : `<span class="err">Unverified (Locked)</span>`;
    const status = c.is_expired ? "Closed" : "Open";

    rows += `
      <tr>
        <td>${c.crop_name}</td>
        <td>${gateText}</td>
        <td>${c.reference_price}</td>
        <td>${c.min_allowed_price} – ${c.max_allowed_price}</td>
        <td>+${c.min_bid_increment}</td>
        <td><b>${c.highest_bid}</b></td>
        <td>${status}</td>
      </tr>
    `;
    options += `<option value="${c.crop_id}">${c.crop_name} ${isVerified ? "" : "(Unverified)"}</option>`;
  });

  document.getElementById("cropsTable").innerHTML = rows;

  const actionDiv = document.getElementById("actionSection");
  if (currentUser.role === "Buyer") {
    actionDiv.innerHTML = `
      <h4>Place a Per-Unit Bid (Buyer)</h4>
      <select id="bidCropId">${options}</select>
      <input id="bidAmount" type="number" step="0.5" placeholder="Unit Bid (BDT)">
      <button onclick="placeBid()">Submit Bid</button>
      <p id="actionMsg"></p>
    `;
  } else if (currentUser.role === "UNO") {
    actionDiv.innerHTML = `
      <h4>Set / Update UNO Bidding Rule</h4>
      <select id="ruleCropId">${options}</select><br>
      <input id="refPrice" type="number" step="0.5" placeholder="Ref Price (e.g. 70)">
      <input id="minPct" type="number" step="1" placeholder="Min % (e.g. 90)">
      <input id="maxPct" type="number" step="1" placeholder="Max % (e.g. 120)"><br>
      <input id="minInc" type="number" step="0.5" placeholder="Min Increment (e.g. 2)">
      <input id="maxDur" type="number" step="1" placeholder="Duration Hours (e.g. 48)">
      <button onclick="saveRule()">Save Active Rule</button>
      <p id="actionMsg"></p>
    `;
  } else if (currentUser.role === "Krishi Officer") {
    actionDiv.innerHTML = `
      <h4>Verify Crop Quality & Assign Lot (Krishi Officer)</h4>
      <select id="inspCropId">${options}</select><br>
      <input id="inspQty" type="number" step="1" placeholder="Verified Qty (e.g. 250)">
      <select id="inspGrade">
        <option value="Grade A">Grade A</option>
        <option value="Grade B">Grade B</option>
        <option value="Grade C">Grade C</option>
      </select><br>
      <input id="inspLot" type="text" placeholder="LOT Group (e.g. LOT-RICE-01)">
      <input id="inspRemarks" type="text" placeholder="Remarks (e.g. Fresh dry stock)">
      <button onclick="submitInspection()">Verify & Add to Lot</button>
      <p id="actionMsg"></p>
    `;
  }
}

// ==========================================
// FEATURE 7: Aggregated Lots & Combined Bidding
// ==========================================
async function loadLots() {
  const res = await fetch("/api/lots");
  loadedLots = await res.json();

  let rows = `
    <tr>
      <th>LOT Group</th>
      <th>Crop</th>
      <th>Batches</th>
      <th>Total Qty</th>
      <th>Grades</th>
      <th>Highest Unit Bid</th>
      <th>Current Lot Value</th>
      <th>Next Min Lot Bid</th>
    </tr>
  `;
  let lotOptions = "";

  if (loadedLots.length === 0) {
    rows += `<tr><td colspan="8">No aggregated crop lots available yet.</td></tr>`;
  } else {
    loadedLots.forEach(l => {
      rows += `
        <tr>
          <td><b>${l.lot_group}</b></td>
          <td>${l.crop_name}</td>
          <td>${l.batch_count}</td>
          <td><b>${l.total_quantity} ${l.unit}</b></td>
          <td>${l.grades}</td>
          <td>${l.highest_unit_bid}</td>
          <td>${l.current_lot_value} BDT</td>
          <td>${l.min_next_total_bid} – ${l.max_total_bid} BDT</td>
        </tr>
      `;
      lotOptions += `<option value="${l.lot_group}">${l.lot_group} — ${l.crop_name} (${l.total_quantity} ${l.unit})</option>`;
    });
  }
  document.getElementById("lotsTable").innerHTML = rows;

  const lotBidDiv = document.getElementById("lotBidSection");
  if (currentUser.role === "Buyer" && loadedLots.length > 0) {
    lotBidDiv.innerHTML = `
      <h4>Place Combined Lot Bid (Buyer)</h4>
      <select id="lotSelect" onchange="updateLotBidPreview()">${lotOptions}</select>
      <input id="lotBidAmount" type="number" step="10" placeholder="Total Combined Bid (BDT)" oninput="updateLotBidPreview()">
      <button onclick="placeLotBid()">Submit Combined Lot Bid</button>
      <p id="lotBidPreview" class="hint"></p>
      <p id="lotBidMsg"></p>
    `;
    updateLotBidPreview();
  } else {
    lotBidDiv.innerHTML = `<p class="hint">Tip: Krishi Officers and UNO can group or regroup verified batches into shared LOT groups in the Verification Records table below.</p>`;
  }
}

function updateLotBidPreview() {
  const selectEl = document.getElementById("lotSelect");
  const previewEl = document.getElementById("lotBidPreview");
  if (!selectEl || !previewEl) return;

  const lot = loadedLots.find(l => l.lot_group === selectEl.value);
  if (!lot) return;

  const totalInput = parseFloat(document.getElementById("lotBidAmount").value);
  const qty = Number(lot.total_quantity);
  let text = `Allowed Total Lot Bid: ${lot.min_next_total_bid} to ${lot.max_total_bid} BDT (Unit: ${lot.min_next_unit_bid} to ${lot.max_allowed_price}/${lot.unit})`;
  if (!isNaN(totalInput) && totalInput > 0 && qty > 0) {
    const unitCalc = (totalInput / qty).toFixed(2);
    text = `Calculated Unit Price: ${unitCalc} BDT/${lot.unit} | ` + text;
  }
  previewEl.innerText = text;
}

async function placeLotBid() {
  const lot_group = document.getElementById("lotSelect").value;
  const total_bid_amount = parseFloat(document.getElementById("lotBidAmount").value);
  const msgEl = document.getElementById("lotBidMsg");

  if (isNaN(total_bid_amount) || total_bid_amount <= 0) {
    msgEl.className = "err";
    msgEl.innerText = "Please enter a valid total combined bid amount.";
    return;
  }

  const res = await fetch("/api/lots/bid", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lot_group, total_bid_amount })
  });
  const data = await res.json();

  if (res.ok) {
    await loadCropsAndActions();
    await loadLots();
    await loadBidsMonitor();
    await loadPriceComparison();
    const updatedMsg = document.getElementById("lotBidMsg");
    if (updatedMsg) {
      updatedMsg.className = data.is_flagged ? "err" : "ok";
      updatedMsg.innerText = data.message;
    }
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Combined lot bid failed.";
  }
}

async function reassignLot(inspectionId, currentLot) {
  const newLot = prompt("Enter LOT Group name to aggregate this batch into:", currentLot === "-" ? "LOT-RICE-01" : currentLot);
  if (newLot === null || !newLot.trim()) return;

  const res = await fetch(`/api/inspections/${inspectionId}/lot`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lot_group: newLot.trim() })
  });
  const data = await res.json();
  const msgEl = document.getElementById("lotAssignMsg");

  if (res.ok) {
    msgEl.className = "ok";
    msgEl.innerText = data.message;
    await loadLots();
    await loadInspections();
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Failed to update LOT group.";
  }
}

async function loadBidsMonitor() {
  const flaggedOnly = document.getElementById("flaggedOnlyCheck").checked;
  const res = await fetch(`/api/bids?flagged_only=${flaggedOnly}`);
  const bids = await res.json();

  const flaggedCount = bids.filter(b => b.is_flagged).length;
  document.getElementById("flagSummary").innerHTML = flaggedCount > 0
    ? `<b class="err">Flagged Bids: ${flaggedCount}</b>`
    : `<span class="ok">No flagged bids</span>`;

  const isUNO = currentUser.role === "UNO";
  let rows = `
    <tr>
      <th>ID</th>
      <th>Time</th>
      <th>Crop</th>
      <th>Buyer</th>
      <th>Amount</th>
      <th>Status</th>
      <th>Flag Reason</th>
      ${isUNO ? "<th>UNO Action</th>" : ""}
    </tr>
  `;

  if (bids.length === 0) {
    rows += `<tr><td colspan="${isUNO ? 8 : 7}">No bids to display.</td></tr>`;
  } else {
    bids.forEach(b => {
      const statusCell = b.is_flagged
        ? `<b class="err">FLAGGED</b>`
        : `<span class="ok">Normal</span>`;
      const actionCell = isUNO
        ? `<td>${
            b.is_flagged
              ? `<button onclick="toggleBidFlag(${b.bid_id}, false)">Clear Flag</button>`
              : `<button onclick="toggleBidFlag(${b.bid_id}, true)">Flag</button>`
          }</td>`
        : "";

      rows += `
        <tr>
          <td>#${b.bid_id}</td>
          <td>${b.bid_time}</td>
          <td>${b.crop_name}</td>
          <td>${b.buyer_name}</td>
          <td><b>${b.bid_amount}</b></td>
          <td>${statusCell}</td>
          <td>${b.flag_reason}</td>
          ${actionCell}
        </tr>
      `;
    });
  }

  document.getElementById("bidsMonitorTable").innerHTML = rows;
}

async function toggleBidFlag(bidId, shouldFlag) {
  let reason = "";
  if (shouldFlag) {
    const input = prompt("Enter reason for flagging this bid:", "Suspected price manipulation");
    if (input === null) return;
    reason = input;
  }

  const res = await fetch(`/api/bids/${bidId}/flag`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_flagged: shouldFlag, flag_reason: reason })
  });
  const data = await res.json();
  const msgEl = document.getElementById("flagMsg");

  if (res.ok) {
    msgEl.className = "ok";
    msgEl.innerText = data.message;
    await loadBidsMonitor();
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Action failed.";
  }
}

async function loadInspections() {
  const res = await fetch("/api/inspections");
  const list = await res.json();
  const canEditLot = currentUser.role === "Krishi Officer" || currentUser.role === "UNO";

  let rows = `
    <tr>
      <th>Date</th>
      <th>Crop</th>
      <th>Officer</th>
      <th>Quantity</th>
      <th>Grade</th>
      <th>LOT Group</th>
      <th>Remarks</th>
      ${canEditLot ? "<th>Aggregate</th>" : ""}
    </tr>
  `;

  list.forEach(item => {
    const safeLot = item.lot_group.replace(/'/g, "");
    const lotAction = canEditLot
      ? `<td><button onclick="reassignLot(${item.inspection_id}, '${safeLot}')">Set LOT</button></td>`
      : "";

    rows += `
      <tr>
        <td>${item.inspection_date}</td>
        <td>${item.crop_name}</td>
        <td>${item.officer_name}</td>
        <td>${item.verified_quantity} ${item.unit}</td>
        <td>${item.verified_grade}</td>
        <td><b>${item.lot_group}</b></td>
        <td>${item.remarks}</td>
        ${lotAction}
      </tr>
    `;
  });

  document.getElementById("inspectionsTable").innerHTML = rows;
}

async function loadPriceComparison() {
  const res = await fetch("/api/price-comparison");
  const items = await res.json();

  let rows = `
    <tr>
      <th>Crop</th>
      <th>Current Ref Price</th>
      <th>Hist. Avg Bid</th>
      <th>Hist. Min – Max</th>
      <th>Total Bids</th>
      <th>Avg vs Ref</th>
    </tr>
  `;
  let selectOptions = "";

  items.forEach(c => {
    const hasBids = Number(c.total_bids) > 0;
    const diffNum = Number(c.avg_vs_ref_pct);
    const diffText = hasBids
      ? `<span class="${diffNum >= 0 ? "ok" : "err"}">${diffNum > 0 ? "+" : ""}${diffNum}%</span>`
      : "No bids yet";

    rows += `
      <tr>
        <td>${c.crop_name} (${c.unit})</td>
        <td>${c.current_ref_price}</td>
        <td>${hasBids ? c.avg_bid_price : "-"}</td>
        <td>${hasBids ? `${c.min_bid_price} – ${c.max_bid_price}` : "-"}</td>
        <td>${c.total_bids}</td>
        <td>${diffText}</td>
      </tr>
    `;
    selectOptions += `<option value="${c.crop_id}">${c.crop_name}</option>`;
  });

  document.getElementById("priceCompTable").innerHTML = rows;
  const selectEl = document.getElementById("historyCropSelect");
  const prevVal = selectEl.value;
  selectEl.innerHTML = selectOptions;
  if (prevVal) selectEl.value = prevVal;

  await loadCropTimeline();
}

async function loadCropTimeline() {
  const cropId = document.getElementById("historyCropSelect").value;
  if (!cropId) return;

  const res = await fetch(`/api/price-history/${cropId}`);
  const data = await res.json();

  let bidRows = `
    <tr>
      <th>Date</th>
      <th>Bids Count</th>
      <th>Min Bid</th>
      <th>Avg Bid</th>
      <th>Max Bid</th>
    </tr>
  `;
  if (data.daily_bids.length === 0) {
    bidRows += `<tr><td colspan="5">No bids recorded for this crop yet.</td></tr>`;
  } else {
    data.daily_bids.forEach(d => {
      bidRows += `
        <tr>
          <td>${d.bid_date}</td>
          <td>${d.bid_count}</td>
          <td>${d.min_bid}</td>
          <td><b>${d.avg_bid}</b></td>
          <td>${d.max_bid}</td>
        </tr>
      `;
    });
  }
  document.getElementById("dailyBidsTable").innerHTML = bidRows;

  let ruleRows = `
    <tr>
      <th>Effective Date</th>
      <th>Ref Price</th>
      <th>Allowed % Range</th>
      <th>Set By (UNO)</th>
      <th>Status</th>
    </tr>
  `;
  data.rule_history.forEach(r => {
    ruleRows += `
      <tr>
        <td>${r.effective_date}</td>
        <td><b>${r.reference_price}</b></td>
        <td>${r.min_price_percent}% – ${r.max_price_percent}%</td>
        <td>${r.uno_name}</td>
        <td>${r.is_active ? '<span class="ok">Active</span>' : "Historical"}</td>
      </tr>
    `;
  });
  document.getElementById("ruleHistoryTable").innerHTML = ruleRows;
}

async function placeBid() {
  const crop_id = parseInt(document.getElementById("bidCropId").value);
  const bid_amount = parseFloat(document.getElementById("bidAmount").value);
  const msgEl = document.getElementById("actionMsg");

  if (isNaN(bid_amount)) {
    msgEl.className = "err";
    msgEl.innerText = "Please enter a valid bid amount.";
    return;
  }

  const res = await fetch("/api/bids", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ crop_id, bid_amount })
  });
  const data = await res.json();

  if (res.ok) {
    await loadCropsAndActions();
    await loadLots();
    await loadBidsMonitor();
    await loadPriceComparison();
    const updatedMsg = document.getElementById("actionMsg");
    updatedMsg.className = data.is_flagged ? "err" : "ok";
    updatedMsg.innerText = data.message;
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Invalid input.";
  }
}

async function saveRule() {
  const msgEl = document.getElementById("actionMsg");
  const payload = {
    crop_id: parseInt(document.getElementById("ruleCropId").value),
    reference_price: parseFloat(document.getElementById("refPrice").value),
    min_price_percent: parseFloat(document.getElementById("minPct").value),
    max_price_percent: parseFloat(document.getElementById("maxPct").value),
    min_bid_increment: parseFloat(document.getElementById("minInc").value),
    max_bidding_duration: parseInt(document.getElementById("maxDur").value)
  };

  if (Object.values(payload).some(v => isNaN(v))) {
    msgEl.className = "err";
    msgEl.innerText = "Please fill in all rule fields with valid numbers.";
    return;
  }

  const res = await fetch("/api/rules", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json();

  if (res.ok) {
    await loadCropsAndActions();
    await loadLots();
    await loadPriceComparison();
    const updatedMsg = document.getElementById("actionMsg");
    updatedMsg.className = "ok";
    updatedMsg.innerText = data.message;
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Failed to save rule.";
  }
}

async function submitInspection() {
  const msgEl = document.getElementById("actionMsg");
  const payload = {
    crop_id: parseInt(document.getElementById("inspCropId").value),
    verified_quantity: parseFloat(document.getElementById("inspQty").value),
    verified_grade: document.getElementById("inspGrade").value,
    lot_group: document.getElementById("inspLot").value,
    remarks: document.getElementById("inspRemarks").value
  };

  if (isNaN(payload.verified_quantity) || payload.verified_quantity <= 0) {
    msgEl.className = "err";
    msgEl.innerText = "Please enter a valid positive quantity.";
    return;
  }

  const res = await fetch("/api/inspections", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json();

  if (res.ok) {
    await loadCropsAndActions();
    await loadLots();
    await loadInspections();
    const updatedMsg = document.getElementById("actionMsg");
    updatedMsg.className = "ok";
    updatedMsg.innerText = data.message;
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Verification failed.";
  }
}

checkSession();