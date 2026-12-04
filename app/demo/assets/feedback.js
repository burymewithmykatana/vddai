"use strict";

function createPredictionFeedback(request) {
  const view = document.getElementById("prediction-feedback");
  const heading = document.getElementById("feedback-heading");
  const form = document.getElementById("feedback-form");
  const label = document.getElementById("feedback-label");
  const submit = document.getElementById("submit-feedback");
  const retry = document.getElementById("refresh-feedback");
  const status = document.getElementById("feedback-status");
  const labelNames = new Map([["normal", "Normal"], ["anomalous", "Anomalous"]]);
  let active = null;

  function clear() {
    active?.controller.abort();
    active = null;
    form.reset();
    form.hidden = true;
    retry.hidden = true;
    status.textContent = "";
    view.hidden = true;
  }

  function showSaved(caption) {
    const moveFocus = form.contains(document.activeElement) || document.activeElement === retry;
    form.hidden = true;
    retry.hidden = true;
    status.textContent = "Your feedback: " + caption + ".";
    if (moveFocus) {
      heading.focus();
    }
  }

  async function sync(current, submission = null) {
    const { signal } = current.controller;
    const path = "/predictions/" + current.id + "/feedback";
    current.pending = true;
    submit.setAttribute("aria-disabled", "true");
    retry.setAttribute("aria-disabled", "true");
    label.disabled = true;
    status.textContent = submission ? "Saving feedback…" : "Checking for saved feedback…";

    try {
      let response;
      if (submission) {
        response = await request(path, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ label: submission }),
          signal,
        }).catch(() => null);
        if (active !== current) {
          return;
        }
      }
      const readStored = !response?.ok;
      if (readStored) {
        response = await request(path, { signal });
      }
      if (active !== current) {
        return;
      }
      if (!response?.ok) {
        throw new Error("Feedback unavailable.");
      }
      const data = await response.json();
      if (active !== current) {
        return;
      }
      if (data === null && readStored) {
        const moveFocus = document.activeElement === retry;
        form.hidden = false;
        label.disabled = false;
        retry.hidden = true;
        status.textContent = submission ? "No saved feedback was found. You can retry." : "";
        if (moveFocus) {
          label.focus();
        }
        return;
      }
      if (data?.prediction_id !== current.id || !labelNames.has(data.label)) {
        throw new Error("Invalid feedback response.");
      }
      showSaved(labelNames.get(data.label));
    } catch {
      if (active === current) {
        retry.hidden = false;
        status.textContent = form.hidden
          ? "Feedback is unavailable. Check feedback to try again."
          : "The save could not be confirmed. Check feedback or retry the same label.";
      }
    } finally {
      if (active === current) {
        current.pending = false;
        submit.removeAttribute("aria-disabled");
        retry.removeAttribute("aria-disabled");
      }
    }
  }

  function open(id) {
    if (active?.id === id) {
      return;
    }
    clear();
    active = { id, controller: new AbortController(), pending: false };
    view.hidden = false;
    void sync(active);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (active && !active.pending && labelNames.has(label.value)) {
      void sync(active, label.value);
    }
  });
  retry.addEventListener("click", () => {
    if (active && !active.pending) {
      void sync(active);
    }
  });

  return { open, clear };
}
