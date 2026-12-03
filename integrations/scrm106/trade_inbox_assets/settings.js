"use strict";

const account = document.getElementById("account");
const connections = document.getElementById("connections");
const logout = document.getElementById("logout");
const connectionNames = {online: "在线", offline: "断连", unknown: "待核对"};

async function readSettings() {
    try {
        const [auth, status] = await Promise.all([fetch("/api/auth/status"), fetch("/api/trade-inbox")]);
        if (status.status === 401) {
            location.replace("/login");
            return;
        }
        if (!auth.ok || !status.ok) throw new Error("settings_unavailable");
        const session = await auth.json();
        const inbox = await status.json();
        account.textContent = session.user?.username ? `当前登录：${session.user.username}` : "当前已登录";
        connections.textContent = `企微：${connectionNames[inbox.wecom.state]} · 工作台：${connectionNames[inbox.workbench.state]}`;
    } catch {
        account.textContent = "未能核对技术状态，可返回消息页重试。";
        connections.textContent = "";
    }
}

logout.addEventListener("click", async () => {
    logout.disabled = true;
    try {
        const response = await fetch("/api/auth/logout", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
        if (!response.ok) throw new Error("logout_failed");
        location.replace("/login");
    } catch {
        account.textContent = "退出登录未完成，请重试。";
        logout.disabled = false;
    }
});

readSettings();
