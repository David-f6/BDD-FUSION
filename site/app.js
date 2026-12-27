const $ = (id) => document.getElementById(id);
const files = [null, null];
const number = new Intl.NumberFormat("fr-FR");
let worker, output, busy = false;

function showError(text) {
  $("error").textContent = text;
  $("error").hidden = !text;
}

function refresh() {
  $("go").disabled = busy || !files[0] || !files[1];
  document.querySelectorAll(".slot input").forEach((i) => { i.disabled = busy; });
}

function setFile(index, file) {
  if (!file || busy) return;
  $("result").hidden = true;
  if (!/\.jwlibrary$/i.test(file.name)) {
    showError(`« ${file.name} » n’est pas une sauvegarde JW Library. Choisis un fichier qui se termine par .jwlibrary.`);
    return;
  }
  showError("");
  files[index] = file;
  const slot = document.querySelector(`[data-slot="${index}"]`);
  slot.classList.add("filled");
  slot.querySelector(".slot-info").textContent =
    `${file.name} (${(file.size / 1e6).toLocaleString("fr-FR", { maximumFractionDigits: 1 })} Mo)`;
  startWorker(); // charge le moteur pendant que la personne choisit l'autre fichier
  refresh();
}

function startWorker() {
  if (worker) return;
  worker = new Worker("worker.js", { type: "module" });
  worker.onmessage = ({ data }) => {
    if (data.type === "status") $("status").textContent = data.text;
    else if (data.type === "done") finish(data);
    else fail(data.text);
  };
  worker.onerror = () => {
    worker = null;
    fail("Le moteur de fusion n’a pas pu démarrer. Vérifie ta connexion et recharge la page.");
  };
}

function fail(text) {
  busy = false;
  $("status").textContent = "";
  showError(text);
  refresh();
}

function finish({ bytes, name, totals, added, conflicts, report }) {
  busy = false;
  $("status").textContent = "";
  output = new File([bytes], name, { type: "application/octet-stream" });
  if ($("download").href) URL.revokeObjectURL($("download").href);
  $("download").href = URL.createObjectURL(output);
  $("download").download = name;
  $("share").hidden = !navigator.canShare?.({ files: [output] });
  $("totals").replaceChildren(...totals.map(([label, value]) => {
    const row = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = number.format(value);
    row.append(dt, dd);
    return row;
  }));
  $("added").textContent = added;
  $("conflicts").hidden = !conflicts;
  $("conflicts").open = false;
  $("conflicts").querySelector("summary").textContent =
    conflicts === 1 ? "1 conflit résolu" : `${number.format(conflicts)} conflits résolus`;
  $("report").textContent = report;
  $("result").hidden = false;
  $("result").focus();
  refresh();
}

document.querySelectorAll(".slot").forEach((slot) => {
  const index = Number(slot.dataset.slot);
  slot.querySelector("input").addEventListener("change", (e) => {
    setFile(index, e.target.files[0]);
    e.target.value = "";
  });
  slot.addEventListener("dragover", (e) => { e.preventDefault(); slot.classList.add("over"); });
  slot.addEventListener("dragleave", () => slot.classList.remove("over"));
  slot.addEventListener("drop", (e) => {
    e.preventDefault();
    slot.classList.remove("over");
    setFile(index, e.dataTransfer.files[0]);
  });
});

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (busy || !files[0] || !files[1]) return;
  busy = true;
  refresh();
  showError("");
  $("result").hidden = true;
  $("status").textContent = "Préparation…";
  try {
    const input = await Promise.all(files.map(async (f) => ({ name: f.name, bytes: new Uint8Array(await f.arrayBuffer()) })));
    startWorker();
    worker.postMessage(input, input.map((f) => f.bytes.buffer));
  } catch {
    fail("Impossible de lire un des fichiers. S’il est dans le cloud, télécharge-le d’abord sur ton appareil.");
  }
});

$("share").addEventListener("click", async () => {
  try {
    await navigator.share({ files: [output] });
  } catch (err) {
    if (err.name !== "AbortError") showError("Le partage a échoué. Utilise plutôt Télécharger.");
  }
});
