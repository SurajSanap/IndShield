"use strict";

function formatCameraAddress(event) {
    if (event.isComposing) return;
    const address = event.target;
    const atEnd = address.selectionStart === address.value.length;
    const groups = address.value.replace(/,/g, ".").replace(/[^0-9.]/g, "").replace(/\.{2,}/g, ".")
        .split(".").slice(0, 4).map((group) => group.slice(0, 3));
    const last = groups.at(-1);
    const number = Number(last);
    // Two digits above 25 cannot be extended to a valid three-digit octet.
    const complete = (last.length === 3 && number <= 255) || (last.length === 2 && number > 25);
    const addDot = atEnd && event.inputType?.startsWith("insert") && groups.length < 4 && complete;
    const formatted = groups.join(".") + (addDot ? "." : "");
    if (address.value !== formatted) address.value = formatted;
}

document.querySelectorAll("[data-camera-settings]").forEach((form) => {
    const methods = form.elements.source_kind;
    const cameraId = form.elements.Cam_id;
    const address = form.elements.source_ip;
    const port = form.elements.source_port;
    const fields = form.querySelectorAll("[data-source-fields]");
    const picks = Array.from(form.querySelectorAll("[data-camera-pick]"));
    const pickList = form.querySelector("[data-camera-picks]");
    let portEdited = false;

    function updateMode() {
        for (const group of fields) {
            const active = group.dataset.sourceFields === methods.value;
            group.hidden = !active;
            for (const input of group.querySelectorAll("input")) {
                input.disabled = !active;
                input.required = active;
            }
        }
    }

    function updateSuggestions() {
        if (!pickList) return;
        const matches = picks.filter((item) => item.dataset.address.startsWith(address.value));
        for (const item of picks) item.hidden = !matches.includes(item);
        pickList.hidden = matches.length === 0;
    }

    function useConfiguredPort() {
        const matchingPorts = new Set(picks.filter((item) => item.dataset.address === address.value)
            .map((item) => item.dataset.port));
        if (!portEdited && matchingPorts.size === 1) port.value = [...matchingPorts][0];
    }

    for (const method of methods) method.addEventListener("change", updateMode);

    address.addEventListener("input", (event) => {
        formatCameraAddress(event);
        useConfiguredPort();
        updateSuggestions();
    });

    port.addEventListener("input", () => { portEdited = true; });

    function pasteCameraAddress(event) {
        const text = event.clipboardData?.getData("text").trim();
        const match = text?.match(/^(?:(?:https?|rtsps?):\/\/)?([0-9]{1,3}(?:\.[0-9]{1,3}){3})(?::([0-9]{1,5}))?(?:\/[^\s]*)?$/i);
        if (!match) return;
        event.preventDefault();
        methods.value = "ip";
        updateMode();
        address.value = match[1];
        if (match[2]) {
            port.value = match[2];
            portEdited = true;
        } else {
            portEdited = false;
            useConfiguredPort();
        }
        updateSuggestions();
        port.focus({preventScroll: true});
    }
    cameraId.addEventListener("paste", pasteCameraAddress);
    address.addEventListener("paste", pasteCameraAddress);

    for (const item of picks) {
        item.addEventListener("click", () => {
            const matches = picks.filter((pick) => pick.dataset.address === item.dataset.address
                && pick.dataset.port === item.dataset.port);
            if (matches.length > 1) {
                methods.value = "name";
                updateMode();
                cameraId.value = item.dataset.name;
                cameraId.focus({preventScroll: true});
                return;
            }
            address.value = item.dataset.address;
            port.value = item.dataset.port;
            portEdited = false;
            updateSuggestions();
            address.focus({preventScroll: true});
            address.setSelectionRange(address.value.length, address.value.length);
        });
    }

    updateMode();
    updateSuggestions();
});

document.querySelectorAll("[data-desktop-camera-settings]").forEach((form) => {
    const methods = form.elements.source_kind;
    const address = form.elements.source_ip;
    const port = form.elements.source_port;
    const groups = form.querySelectorAll("[data-source-fields]");

    function updateMode() {
        for (const group of groups) {
            const active = group.dataset.sourceFields === methods.value;
            group.hidden = !active;
            for (const input of group.querySelectorAll("input")) {
                input.disabled = !active;
                input.required = active && input !== port;
            }
        }
    }

    for (const method of methods) method.addEventListener("change", updateMode);
    address.addEventListener("input", formatCameraAddress);
    address.addEventListener("paste", (event) => {
        const text = event.clipboardData?.getData("text").trim();
        const match = text?.match(/^([0-9]{1,3}(?:\.[0-9]{1,3}){3})(?::([0-9]{1,5}))?$/);
        if (!match) return;
        event.preventDefault();
        address.value = match[1];
        if (match[2]) port.value = match[2];
    });
    updateMode();
});
