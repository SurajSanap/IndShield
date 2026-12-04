"use strict";

const form = document.querySelector("[data-chat-form]");
const log = document.querySelector("[data-chat-log]");
const mode = document.querySelector("[data-chat-mode]");
const history = [];

function addMessage(content, role) {
    const entry = document.createElement("p");
    entry.className = role === "user" ? "chat-message user" : "chat-message";
    entry.textContent = content;
    log.append(entry);
    log.scrollTop = log.scrollHeight;
    return entry;
}

form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = form.elements.message;
    const button = form.querySelector("button");
    const message = field.value.trim();
    if (!message || button.disabled) return;

    addMessage(message, "user");
    const pending = addMessage("Looking up guidance…", "assistant");
    field.value = "";
    button.disabled = true;
    try {
        const response = await fetch(form.action, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": form.elements._csrf.value },
            body: JSON.stringify({ message, history: history.slice(-8) }),
        });
        const result = await response.json();
        pending.textContent = result.response || result.error || "Please try again.";
        if (response.ok && result.response) {
            mode.textContent = result.source === "gemini" ? "Gemini" : "Local help";
            history.push({ role: "user", text: message }, { role: "model", text: result.response });
        }
    } catch {
        pending.textContent = "The response could not be loaded. Refresh the page and try again.";
    } finally {
        button.disabled = false;
        log.scrollTop = log.scrollHeight;
        field.focus();
    }
});
