"use strict";

(() => {
    const {introKey, introSession} = document.currentScript.dataset;
    if (typeof HTMLDialogElement === "undefined") return;
    try {
        if (localStorage.getItem(introKey) === introSession) return;
    } catch {
        return;
    }

    const root = document.documentElement;
    root.classList.add("dashboard-intro-pending");

    function showDashboard() {
        root.classList.remove("dashboard-intro-pending");
        document.dispatchEvent(new Event("indshield:dashboard-ready"));
    }

    document.addEventListener("DOMContentLoaded", async () => {
        const dialog = document.querySelector("[data-dashboard-intro]");
        const loading = dialog?.querySelector("[data-intro-loading]");
        const scene = dialog?.querySelector("[data-intro-scene]");
        const photo = dialog?.querySelector("[data-intro-photo]");
        const controls = dialog?.querySelector("[data-intro-countdown]");
        const progress = dialog?.querySelector("[data-intro-progress]");
        const proceed = dialog?.querySelector("[data-intro-open]");
        const pause = dialog?.querySelector("[data-intro-pause]");
        if (!loading || !scene || !photo || !controls || !progress || !proceed || !pause) {
            showDashboard();
            return;
        }

        const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
        let countdown;
        let paused = false;
        let finishing = false;

        function finish() {
            if (finishing) return;
            finishing = true;
            countdown?.cancel();
            try {
                localStorage.setItem(introKey, introSession);
            } catch {}

            const close = () => {
                dialog.close();
                showDashboard();
                document.getElementById("main")?.focus({preventScroll: true});
            };
            if (motion.matches || !dialog.open) {
                close();
            } else {
                dialog.dataset.closing = "";
                setTimeout(close, 200);
            }
        }

        function updateCountdown() {
            if (!countdown || finishing) return;
            controls.hidden = motion.matches;
            if (paused || document.hidden || motion.matches) countdown.pause();
            else countdown.play();
        }

        proceed.addEventListener("click", finish);
        dialog.addEventListener("cancel", (event) => {
            event.preventDefault();
            finish();
        });
        pause.addEventListener("click", () => {
            paused = !paused;
            pause.textContent = paused ? "Resume countdown" : "Pause countdown";
            updateCountdown();
        });
        document.addEventListener("visibilitychange", updateCountdown);
        motion.addEventListener("change", updateCountdown);

        try {
            dialog.showModal();
        } catch {
            showDashboard();
            return;
        }

        photo.src = photo.dataset.src;
        const wait = (duration) => new Promise((resolve) => setTimeout(resolve, duration));
        await Promise.all([
            wait(motion.matches ? 0 : 650),
            Promise.race([photo.decode().catch(() => {}), wait(1400)]),
        ]);
        if (finishing) return;
        loading.hidden = true;
        scene.hidden = false;

        if (!motion.matches && typeof progress.animate === "function") {
            countdown = progress.animate([{transform: "scaleX(0)"}, {transform: "scaleX(1)"}],
                {duration: 12000, fill: "forwards"});
            countdown.addEventListener("finish", finish, {once: true});
            updateCountdown();
        }
    }, {once: true});
})();
