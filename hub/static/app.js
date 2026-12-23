"use strict";
// Pembantu bersama layar ClassGate. Teks selalu dipasang lewat textContent.
const csrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content ?? "";

async function api(path, {method = "POST", body} = {}) {
  const options = {method, headers: {"X-CSRF-Token": csrfToken()}};
  if (body instanceof FormData) {
    options.body = body;
  } else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Hub tidak terjangkau. Periksa jaringan lalu coba lagi.");
  }
  if (response.status === 401) {
    window.location.href = "/login";
    throw new Error("Sesi telah berakhir.");
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.error?.message ?? "Permintaan gagal.");
  return data;
}

function notify(text, ok = false) {
  const box = document.getElementById("pesan");
  box.className = `alert ${ok ? "alert-success" : "alert-danger"} py-2`;
  box.textContent = text;
  box.hidden = false;
  box.scrollIntoView({block: "nearest"});
}

// Jalankan aksi tombol sekali; galat tampil di kotak pesan.
async function run(button, action) {
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    notify(error.message);
  } finally {
    button.disabled = false;
  }
}

// Untuk teks yang harus masuk ke innerHTML.
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

document.getElementById("keluar")?.addEventListener("click", async (event) => {
  const portal = window.location.pathname.startsWith("/portal");
  await run(event.target, async () => {
    await api(portal ? "/api/v1/portal/auth/logout" : "/api/v1/auth/logout");
    window.location.href = portal ? "/portal/login" : "/login";
  });
});
