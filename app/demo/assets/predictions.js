"use strict";

function createPredictionDemo(request, refreshModelCatalog) {
  const view = document.getElementById("prediction-view");
  const form = document.getElementById("prediction-form");
  const image = document.getElementById("prediction-image");
  const submit = document.getElementById("submit-prediction");
  const uploadStatus = document.getElementById("upload-status");
  const jobView = document.getElementById("job-view");
  const jobHeading = document.getElementById("job-heading");
  const jobStatus = document.getElementById("job-status");
  const jobRefresh = document.getElementById("refresh-job");
  const jobResult = document.getElementById("job-result");
  const feedback = createPredictionFeedback(request);
  const resultFields = new Map([
    ["predicted_label", document.getElementById("job-label")],
    ["anomaly_score", document.getElementById("job-score")],
    ["threshold", document.getElementById("job-threshold")],
    ["model_version", document.getElementById("job-package")],
  ]);
  const historyList = document.getElementById("history-list");
  const historyStatus = document.getElementById("history-status");
  const historyRefresh = document.getElementById("refresh-history");
  const historyPages = document.getElementById("history-pages");
  const previousPage = document.getElementById("history-previous");
  const nextPage = document.getElementById("history-next");
  const statusLabels = new Map([
    ["queued", "Queued"],
    ["processing", "Processing"],
    ["completed", "Completed"],
    ["needs_review", "Needs review"],
    ["failed", "Failed"],
  ]);
  const pageSize = 20;
  const pollInterval = 2000;
  const pollWindow = 120000;
  const uncertainUpload = "The submission could not be confirmed. Check history before submitting again.";

  let modelVersion = null;
  let uploadRequest = null;
  let job = null;
  let historyRequest = null;
  let historyNeedsRefresh = false;
  let historyOffset = 0;
  let moreHistory = false;

  function updateSubmit() {
    submit.disabled = !modelVersion || image.files.length === 0 || uploadRequest !== null;
  }

  function setModel(version) {
    modelVersion = version;
    updateSubmit();
  }

  function uploadError(response) {
    switch (response.status) {
      case 400:
      case 422:
        return "Choose a valid image and try again.";
      case 413:
        return "The image exceeds the upload limit. Choose a smaller image.";
      case 415:
        return "Choose a JPEG, PNG, or WebP image.";
      case 404:
        return "The selected model is no longer available. Choose a model again.";
      case 429:
      case 503: {
        const message = response.status === 429
          ? "The prediction request limit was reached."
          : "Prediction submission is temporarily unavailable.";
        const retryAfter = response.headers.get("Retry-After");
        return /^\d+$/.test(retryAfter ?? "")
          ? message + " Try again in " + retryAfter + " seconds."
          : message + " Try again later.";
      }
      default:
        return uncertainUpload;
    }
  }

  async function upload(event) {
    event.preventDefault();
    if (submit.disabled) {
      return;
    }
    const body = new FormData();
    body.append("image", image.files[0]);
    body.append("model_version", modelVersion);
    const controller = new AbortController();
    uploadRequest = controller;
    updateSubmit();
    uploadStatus.textContent = "Submitting image…";

    try {
      const response = await request("/predictions", { method: "POST", body, signal: controller.signal });
      if (!response || uploadRequest !== controller) {
        return;
      }
      if (response.status !== 202) {
        uploadStatus.textContent = uploadError(response);
        if (response.status === 404) {
          refreshModelCatalog();
        }
        return;
      }
      const prediction = await response.json();
      if (uploadRequest !== controller) {
        return;
      }
      if (!Number.isSafeInteger(prediction.prediction_id) || prediction.prediction_id < 1) {
        throw new Error("Invalid prediction ID.");
      }
      form.reset();
      uploadStatus.textContent = "Image submitted.";
      openJob(prediction.prediction_id, "queued");
      void loadHistory(0);
    } catch {
      if (uploadRequest === controller) {
        uploadStatus.textContent = uncertainUpload;
      }
    } finally {
      if (uploadRequest === controller) {
        uploadRequest = null;
        updateSubmit();
      }
    }
  }

  function stopFollowingJob() {
    feedback.clear();
    if (job) {
      clearTimeout(job.timer);
      job.request?.abort();
      job = null;
    }
    jobStatus.textContent = "";
    jobRefresh.hidden = true;
    jobResult.hidden = true;
    for (const field of resultFields.values()) {
      field.textContent = "";
    }
    jobView.hidden = true;
  }

  function openJob(id, status) {
    stopFollowingJob();
    job = { id, status, deadline: performance.now() + pollWindow, timer: null, request: null };
    jobHeading.textContent = "Prediction #" + id;
    jobStatus.textContent = status === "queued" ? "Queued for inspection." : "Loading prediction…";
    jobView.hidden = false;
    jobHeading.focus();
    void pollJob(job);
  }

  function pausePolling(message) {
    jobStatus.textContent = message;
    jobRefresh.hidden = false;
  }

  function showJob(current, data) {
    const status = data.status;
    const previous = current.status;
    current.status = status;
    if (status === "queued" || status === "processing") {
      const message = status === "queued" ? "Queued for inspection." : "Processing image…";
      if (jobStatus.textContent !== message) {
        jobStatus.textContent = message;
      }
      current.timer = setTimeout(() => void pollJob(current), pollInterval);
      return;
    }
    if (status === "failed") {
      jobStatus.textContent = "Inspection failed.";
    } else if (status === "completed" || status === "needs_review") {
      for (const [name, field] of resultFields) {
        field.textContent = data[name];
      }
      jobResult.hidden = false;
      jobStatus.textContent = status === "completed" ? "Inspection completed." : "Inspection needs review.";
      feedback.open(current.id);
    } else {
      throw new Error("Unknown prediction status.");
    }
    if (previous !== status) {
      if (historyRequest) {
        historyNeedsRefresh = true;
      } else {
        void loadHistory(historyOffset);
      }
    }
  }

  async function pollJob(current) {
    if (job !== current || current.request) {
      return;
    }
    const remaining = current.deadline - performance.now();
    if (remaining <= 0) {
      pausePolling("Automatic status checks paused. Refresh status to continue.");
      return;
    }
    const controller = new AbortController();
    current.request = controller;
    const timeout = setTimeout(() => controller.abort(), remaining);
    try {
      const response = await request("/predictions/" + current.id, { signal: controller.signal });
      if (job !== current) {
        return;
      }
      if (response?.status === 404) {
        jobStatus.textContent = "Prediction unavailable.";
        return;
      }
      if (!response?.ok) {
        throw new Error("Prediction request failed.");
      }
      const data = await response.json();
      if (job === current) {
        showJob(current, data);
      }
    } catch {
      if (job === current) {
        pausePolling(controller.signal.aborted
          ? "Automatic status checks paused. Refresh status to continue."
          : "Prediction status is unavailable. Refresh status to try again.");
      }
    } finally {
      clearTimeout(timeout);
      current.request = null;
    }
  }

  function updateHistoryControls() {
    historyPages.hidden = historyOffset === 0 && !moreHistory;
    previousPage.disabled = historyRequest !== null || historyOffset === 0;
    nextPage.disabled = historyRequest !== null || !moreHistory;
    if (historyRequest) {
      historyRefresh.setAttribute("aria-disabled", "true");
    } else {
      historyRefresh.removeAttribute("aria-disabled");
    }
  }

  function showHistory(predictions, offset) {
    historyOffset = offset;
    moreHistory = predictions.length > pageSize;
    const rows = predictions.slice(0, pageSize).map((prediction) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = "Prediction #" + prediction.id + " · " + statusLabels.get(prediction.status);
      button.addEventListener("click", () => openJob(prediction.id, prediction.status));
      item.append(button);
      return item;
    });
    historyList.replaceChildren(...rows);
    historyStatus.textContent = rows.length === 0 ? "No predictions on this page." : "";
  }

  async function loadHistory(offset) {
    historyRequest?.abort();
    const controller = new AbortController();
    historyRequest = controller;
    historyNeedsRefresh = false;
    updateHistoryControls();
    historyStatus.textContent = "Loading prediction history…";
    try {
      const response = await request(
        "/predictions?owner_only=true&limit=" + (pageSize + 1) + "&offset=" + offset,
        { signal: controller.signal },
      );
      if (!response || historyRequest !== controller) {
        return;
      }
      if (!response.ok) {
        throw new Error("History request failed.");
      }
      const data = await response.json();
      if (historyRequest === controller && !historyNeedsRefresh) {
        showHistory(data, offset);
      }
    } catch {
      if (historyRequest === controller && !historyNeedsRefresh) {
        historyStatus.textContent = "Prediction history is unavailable. Try refreshing.";
      }
    } finally {
      if (historyRequest === controller) {
        historyRequest = null;
        if (historyNeedsRefresh) {
          // Re-read the requested page after a newer terminal status arrived.
          void loadHistory(offset);
        } else {
          updateHistoryControls();
        }
      }
    }
  }

  function open() {
    view.hidden = false;
    void loadHistory(0);
  }

  function close() {
    uploadRequest?.abort();
    uploadRequest = null;
    historyRequest?.abort();
    historyRequest = null;
    historyNeedsRefresh = false;
    stopFollowingJob();
    form.reset();
    setModel(null);
    uploadStatus.textContent = "";
    historyList.replaceChildren();
    historyStatus.textContent = "";
    historyOffset = 0;
    moreHistory = false;
    updateHistoryControls();
    view.hidden = true;
  }

  form.addEventListener("submit", upload);
  image.addEventListener("change", updateSubmit);
  jobRefresh.addEventListener("click", () => {
    jobRefresh.hidden = true;
    job.deadline = performance.now() + pollWindow;
    jobStatus.textContent = "Loading prediction…";
    jobHeading.focus();
    void pollJob(job);
  });
  historyRefresh.addEventListener("click", () => {
    if (!historyRequest) {
      void loadHistory(0);
    }
  });
  previousPage.addEventListener("click", () => void loadHistory(historyOffset - pageSize));
  nextPage.addEventListener("click", () => void loadHistory(historyOffset + pageSize));

  return { open, close, setModel };
}
