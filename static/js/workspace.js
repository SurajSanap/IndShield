"use strict";

const navigation = document.querySelector(".workspace-nav");
const menuButton = document.querySelector("[data-menu-toggle]");
if (navigation && menuButton) {
    function setMenu(open) {
        navigation.classList.toggle("open", open);
        menuButton.setAttribute("aria-expanded", String(open));
    }

    menuButton.addEventListener("click", () => setMenu(!navigation.classList.contains("open")));
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && navigation.classList.contains("open")) {
            setMenu(false);
            menuButton.focus();
        }
    });
    document.addEventListener("click", (event) => {
        if (!navigation.contains(event.target) && !menuButton.contains(event.target)) setMenu(false);
    });
}

document.querySelectorAll("[data-feed]").forEach((panel) => {
    let image = panel.querySelector("img");
    const button = panel.querySelector("[data-feed-toggle]");
    const status = panel.querySelector("[data-feed-status]");
    const message = panel.querySelector("[data-feed-message]");
    const placeholder = panel.querySelector("[data-feed-placeholder]");
    const select = panel.querySelector("[data-feed-select]");
    const checks = panel.querySelector("[data-feed-checks]");
    const fullscreen = panel.querySelector("[data-feed-fullscreen]");
    const details = new Map(Array.from(panel.querySelectorAll("[data-feed-details]"), (item) => [item.dataset.feedDetails, item]));
    let connectionTimeout;

    function setState(state, label, action) {
        panel.dataset.state = state;
        status.textContent = label;
        button.textContent = action;
        if (message) message.textContent = label;
        if (placeholder) placeholder.hidden = state === "live";
    }

    function stop(state, label, action) {
        clearTimeout(connectionTimeout);
        image.removeAttribute("src");
        image.hidden = true;
        setState(state, label, action);
    }

    function start() {
        // Keep callbacks from a cancelled stream from updating the next camera.
        clearTimeout(connectionTimeout);
        image.removeAttribute("src");
        const pending = image.cloneNode();
        pending.hidden = true;
        image.replaceWith(pending);
        image = pending;
        setState("connecting", "Connecting…", "Pause feed");
        pending.addEventListener("load", () => {
            if (pending !== image || panel.dataset.state !== "connecting") return;
            clearTimeout(connectionTimeout);
            image.hidden = false;
            setState("live", "Live", "Pause feed");
        });
        pending.addEventListener("error", () => {
            if (pending !== image || !isStreaming()) return;
            stop("error", "Camera unavailable", "Retry feed");
        });
        connectionTimeout = setTimeout(() => stop("error", "Connection timed out", "Retry feed"), 20000);
        pending.src = panel.dataset.feed;
    }

    function isStreaming() {
        return ["connecting", "live"].includes(panel.dataset.state);
    }

    function selectCamera() {
        const selected = select.selectedOptions[0];
        panel.dataset.feed = selected.dataset.url;
        image.alt = `Live feed for ${selected.textContent.trim()}`;
        const detail = details.get(selected.value);
        if (checks && detail) checks.replaceChildren(detail.content.cloneNode(true));
    }

    button.addEventListener("click", () => {
        if (isStreaming()) stop("idle", "Feed paused", "Resume feed");
        else start();
    });

    if (select) {
        try {
            const saved = sessionStorage.getItem(panel.dataset.feedPreference);
            if (Array.from(select.options).some((option) => option.value === saved)) select.value = saved;
        } catch {}
        selectCamera();
        select.addEventListener("change", () => {
            selectCamera();
            try {
                sessionStorage.setItem(panel.dataset.feedPreference, select.value);
            } catch {}
            start();
        });
    }

    if (fullscreen && document.fullscreenEnabled) {
        fullscreen.hidden = false;
        fullscreen.addEventListener("click", async () => {
            try {
                if (document.fullscreenElement === panel) await document.exitFullscreen();
                else await panel.requestFullscreen();
            } catch {
                fullscreen.focus();
            }
        });
        document.addEventListener("fullscreenchange", () => {
            const active = document.fullscreenElement === panel;
            fullscreen.setAttribute("aria-pressed", String(active));
            fullscreen.setAttribute("aria-label", active ? "Exit full screen" : "Full screen");
            fullscreen.title = active ? "Exit full screen" : "Full screen";
        });
    }

    if (panel.hasAttribute("data-feed-autostart")) {
        if (document.documentElement.classList.contains("dashboard-intro-pending")) {
            document.addEventListener("indshield:dashboard-ready", start, {once: true});
        } else {
            start();
        }
        window.addEventListener("pageshow", (event) => {
            if (event.persisted && !document.documentElement.classList.contains("dashboard-intro-pending")) start();
        });
    }
    window.addEventListener("pagehide", () => {
        if (isStreaming()) stop("idle", "Feed paused", "Resume feed");
    });
});

document.querySelectorAll("[data-copy]").forEach((button) => {
    const field = document.getElementById(button.dataset.copy);
    button.addEventListener("click", async () => {
        if (!navigator.clipboard) {
            field.focus();
            field.select();
            return;
        }
        try {
            await navigator.clipboard.writeText(field.value);
            button.textContent = "Copied";
        } catch {
            field.focus();
            field.select();
        }
    });
});
