let currentUser = null;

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
// FEATURE 1: Regulation-Driven Bidding UI
// ==========================================
async function renderDashboard() {
  const panel = document.getElementById("rolePanel");
  panel.innerHTML = `
    <div class="section">
      <h3>Feature 1: Active Crops & UNO Bidding Rules</h3>
      <table id="cropsTable"></table>
    </div>
    <div id="actionSection" class="section"></div>
  `;

  await loadCropsAndActions();
}

async function loadCropsAndActions() {
  const res = await fetch("/api/crops-with-rules");
  const crops = await res.json();

  let rows = `
    <tr>
      <th>Crop</th>
      <th>Ref Price</th>
      <th>Allowed Range</th>
      <th>Min Increment</th>
      <th>Highest Bid</th>
      <th>Deadline</th>
      <th>Status</th>
    </tr>
  `;
  let options = "";

  crops.forEach(c => {
    const status = c.is_expired ? "Closed" : "Open";
    rows += `
      <tr>
        <td>${c.crop_name} (${c.unit})</td>
        <td>${c.reference_price}</td>
        <td>${c.min_allowed_price} – ${c.max_allowed_price}</td>
        <td>+${c.min_bid_increment}</td>
        <td><b>${c.highest_bid}</b></td>
        <td>${c.deadline}</td>
        <td>${status}</td>
      </tr>
    `;
    options += `<option value="${c.crop_id}">${c.crop_name}</option>`;
  });

  document.getElementById("cropsTable").innerHTML = rows;

  const actionDiv = document.getElementById("actionSection");
  if (currentUser.role === "Buyer") {
    actionDiv.innerHTML = `
      <h4>Place a Bid (Buyer)</h4>
      <select id="bidCropId">${options}</select>
      <input id="bidAmount" type="number" step="0.5" placeholder="Bid Amount (BDT)">
      <button onclick="placeBid()">Submit Bid</button>
      <p id="feature1Msg"></p>
    `;
  } else if (currentUser.role === "UNO") {
    actionDiv.innerHTML = `
      <h4>Set / Update UNO Bidding Rule</h4>
      <select id="ruleCropId">${options}</select><br>
      <input id="refPrice" type="number" step="0.5" placeholder="Ref Price (e.g. 70)">
      <input id="minPct" type="number" step="1" placeholder="Min % (e.g. 90)">
      <input id="maxPct" type="number" step="1" placeholder="Max % (e.g. 120)"><br>
      <input id="minInc" type="number" step="0.5" placeholder="Min Increment (e.g. 2)">
      <input id="maxDur" type="number" step="1" placeholder="Duration in Hours (e.g. 48)">
      <button onclick="saveRule()">Save Active Rule</button>
      <p id="feature1Msg"></p>
    `;
  } else {
    actionDiv.innerHTML = `<p>Krishi Officer inspection panel will be added in Phase 5.2.</p>`;
  }
}

async function placeBid() {
  const crop_id = parseInt(document.getElementById("bidCropId").value);
  const bid_amount = parseFloat(document.getElementById("bidAmount").value);
  const msgEl = document.getElementById("feature1Msg");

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
    msgEl.className = "ok";
    msgEl.innerText = data.message;
    await loadCropsAndActions();
    document.getElementById("feature1Msg").className = "ok";
    document.getElementById("feature1Msg").innerText = data.message;
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Invalid input.";
  }
}

async function saveRule() {
  const msgEl = document.getElementById("feature1Msg");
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
    const updatedMsg = document.getElementById("feature1Msg");
    updatedMsg.className = "ok";
    updatedMsg.innerText = data.message;
  } else {
    msgEl.className = "err";
    msgEl.innerText = typeof data.detail === "string" ? data.detail : "Failed to save rule.";
  }
}

checkSession();