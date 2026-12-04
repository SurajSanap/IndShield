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
    const image = panel.querySelector("img");
    const button = panel.querySelector("button");
    const status = panel.querySelector("[data-feed-status]");
    let connectionTimeout;

    function stop(message) {
        clearTimeout(connectionTimeout);
        image.removeAttribute("src");
        image.hidden = true;
        panel.dataset.state = "idle";
        status.textContent = message;
        button.textContent = "Start feed";
    }

    button.addEventListener("click", () => {
        if (panel.dataset.state !== "idle") {
            stop("Feed stopped");
            return;
        }
        panel.dataset.state = "connecting";
        status.textContent = "Connecting…";
        button.textContent = "Stop feed";
        image.src = panel.dataset.feed;
        connectionTimeout = setTimeout(() => stop("Feed timed out. Try again."), 20000);
    });

    image.addEventListener("load", () => {
        if (panel.dataset.state === "idle") return;
        clearTimeout(connectionTimeout);
        image.hidden = false;
        panel.dataset.state = "live";
        status.textContent = "Feed connected";
    });
    image.addEventListener("error", () => {
        if (panel.dataset.state !== "idle") stop("Camera unavailable. Try again.");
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
