"use strict";

const signInView = document.querySelector("#sign-in-view");
const signInForm = document.querySelector("#sign-in-form");
const signInButton = document.querySelector("#sign-in");
const signInStatus = document.querySelector("#sign-in-status");
const email = document.querySelector("#email");
const password = document.querySelector("#password");
const signOutButton = document.querySelector("#sign-out");
const catalogView = document.querySelector("#catalog-view");
const catalogHeading = document.querySelector("#catalog-heading");
const catalogStatus = document.querySelector("#catalog-status");
const refreshButton = document.querySelector("#refresh");
const modelSelect = document.querySelector("#model-select");
const modelDetails = document.querySelector("#model-details");
const modelFamily = document.querySelector("#model-family");
const datasetCategory = document.querySelector("#dataset-category");
const registryVersion = document.querySelector("#registry-version");
const packageId = document.querySelector("#package-id");

const familyNames = new Map([
  ["resnet18_knn", "ResNet-18 KNN"],
  ["patchcore", "PatchCore"],
]);

let activeSession = null;
let signInRequest = null;
let catalogRequest = null;
let models = [];
let defaultVersion = null;
const predictions = createPredictionDemo(authenticatedRequest, refreshRejectedModel);

function familyName(model) {
  return familyNames.get(model.model_family) ?? model.model_family;
}

function showSelection() {
  const selected = models.find(
    (model) => model.registry_model_version === modelSelect.value,
  );
  modelFamily.textContent = selected ? familyName(selected) : "";
  datasetCategory.textContent = selected?.dataset_category ?? "";
  registryVersion.textContent = selected?.registry_model_version ?? "";
  packageId.textContent = selected?.package_id ?? "";
  modelDetails.hidden = !selected;
  predictions.setModel(defaultVersion === null ? null : selected?.registry_model_version);
}

function clearCatalog() {
  models = [];
  defaultVersion = null;
  modelSelect.replaceChildren(new Option("Select a model", ""));
  modelSelect.disabled = true;
  showSelection();
}

function endSession(message) {
  activeSession = null;
  signInRequest?.abort();
  signInRequest = null;
  catalogRequest?.abort();
  catalogRequest = null;
  signInForm.reset();
  signInButton.disabled = false;
  refreshButton.removeAttribute("aria-disabled");
  catalogStatus.textContent = "";
  clearCatalog();
  predictions.close();
  catalogView.hidden = true;
  signOutButton.hidden = true;
  signInView.hidden = false;
  signInStatus.textContent = message;
  email.focus();
}

function showCatalog(catalog, previousSelection) {
  models = catalog.models;
  defaultVersion = catalog.default_registry_version;
  for (const model of models) {
    const version = model.registry_model_version;
    const sameFamily = models.some(
      (other) => other !== model && other.model_family === model.model_family,
    );
    const versionSuffix = version.slice(-12);
    const suffixIsShared = models.some(
      (other) => other !== model && other.registry_model_version.endsWith(versionSuffix),
    );
    const prefix = version === defaultVersion ? "Default · " : "";
    const label = prefix + familyName(model);
    const versionLabel = suffixIsShared ? version : versionSuffix;
    modelSelect.add(new Option(sameFamily ? label + " · " + versionLabel : label, version));
  }

  modelSelect.disabled = models.length === 0;
  modelSelect.value = previousSelection ?? defaultVersion ?? "";
  if (modelSelect.selectedIndex === -1) {
    modelSelect.value = "";
  }
  showSelection();

  if (models.length === 0) {
    catalogStatus.textContent = "No models are approved for this environment.";
  } else if (previousSelection && !modelSelect.value) {
    catalogStatus.textContent = "The previous selection is no longer approved. Choose a model.";
  } else if (defaultVersion === null) {
    catalogStatus.textContent = "No default model is configured.";
  } else {
    catalogStatus.textContent = "Model catalog loaded.";
  }
}

async function authenticatedRequest(path, { method = "GET", body, headers, signal }) {
  const session = activeSession;
  if (!session) {
    return null;
  }
  const requestHeaders = new Headers(headers);
  requestHeaders.set("Authorization", "Bearer " + session.token);
  const response = await fetch(path, {
    method,
    body,
    headers: requestHeaders,
    cache: "no-store",
    redirect: "error",
    signal,
  });
  if (activeSession !== session || signal.aborted) {
    return null;
  }
  if (response.status === 401 || response.status === 403) {
    endSession("Your session ended. Sign in again.");
    return null;
  }
  return response;
}

function refreshRejectedModel() {
  catalogRequest?.abort();
  catalogRequest = null;
  void loadCatalog("");
}

async function loadCatalog(previousSelection = modelSelect.disabled ? null : modelSelect.value) {
  if (!activeSession || catalogRequest) {
    return;
  }

  const request = new AbortController();
  catalogRequest = request;
  clearCatalog();
  refreshButton.setAttribute("aria-disabled", "true");
  catalogStatus.textContent = "Loading model catalog…";

  try {
    const response = await authenticatedRequest("/models", {
      signal: request.signal,
    });
    if (!response || catalogRequest !== request) {
      return;
    }
    if (!response.ok) {
      throw new Error("Catalog request failed.");
    }
    const catalog = await response.json();
    if (catalogRequest === request) {
      showCatalog(catalog, previousSelection);
    }
  } catch {
    if (catalogRequest === request) {
      clearCatalog();
      catalogStatus.textContent = "The catalog is unavailable. Try refreshing.";
    }
  } finally {
    if (catalogRequest === request) {
      catalogRequest = null;
      refreshButton.removeAttribute("aria-disabled");
    }
  }
}

async function signIn(event) {
  event.preventDefault();
  if (signInButton.disabled) {
    return;
  }

  const request = new AbortController();
  signInRequest = request;
  signInButton.disabled = true;
  signInStatus.textContent = "Signing in…";
  const body = JSON.stringify({ email: email.value.trim(), password: password.value });
  password.value = "";

  try {
    const response = await fetch("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      cache: "no-store",
      redirect: "error",
      signal: request.signal,
    });
    if (signInRequest !== request) {
      return;
    }
    if ([401, 403, 422].includes(response.status)) {
      signInStatus.textContent = "Sign-in failed. Check your credentials and account access.";
      password.focus();
      return;
    }
    if (!response.ok) {
      throw new Error("Sign-in request failed.");
    }
    const session = await response.json();
    if (signInRequest !== request) {
      return;
    }
    if (typeof session.access_token !== "string" || !session.access_token) {
      throw new Error("Sign-in token is missing.");
    }

    activeSession = { token: session.access_token };
    signInStatus.textContent = "";
    signInForm.reset();
    signInView.hidden = true;
    catalogView.hidden = false;
    signOutButton.hidden = false;
    catalogHeading.focus();
    predictions.open();
    void loadCatalog();
  } catch {
    if (signInRequest === request) {
      signInStatus.textContent = "Sign-in is unavailable. Try again.";
      password.focus();
    }
  } finally {
    if (signInRequest === request) {
      signInRequest = null;
      signInButton.disabled = false;
    }
  }
}

signInForm.addEventListener("submit", signIn);
signOutButton.addEventListener("click", () => endSession("Signed out."));
refreshButton.addEventListener("click", () => void loadCatalog());
modelSelect.addEventListener("change", showSelection);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    endSession("");
  }
});
signInButton.disabled = false;
