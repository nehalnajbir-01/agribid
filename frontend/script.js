async function checkSession() {
  const res = await fetch("/api/me");
  if (res.ok) {
    const user = await res.json();
    document.getElementById("loginBox").classList.add("hidden");
    document.getElementById("dashboardBox").classList.remove("hidden");
    document.getElementById("userInfo").innerText = `${user.name} — Role: ${user.role}`;
    document.getElementById("rolePanel").innerHTML = `<p>Logged in as <b>${user.role}</b>. Features will load here in Phase 5.</p>`;
  } else {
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

checkSession();