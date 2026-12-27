// Exécute fusion_jwlibrary.py dans le navigateur grâce à Pyodide. Aucun fichier ne quitte l'appareil.
import { loadPyodide } from "./pyodide/pyodide.mjs";

const GLUE = `
import json, os, shutil, sqlite3, zipfile
from datetime import datetime
import fusion_jwlibrary as fusion

LABELS = (("Note", "notes"), ("UserMark", "surlignages"), ("Bookmark", "marque-pages"),
          ("Tag", "étiquettes"), ("InputField", "champs remplis"))

def counts(path):
    with zipfile.ZipFile(path) as z:
        name = json.loads(z.read("manifest.json").decode("utf-8-sig"))["userDataBackup"].get("databaseName", fusion.DB)
        with open("/count.db", "wb") as f:
            f.write(z.read(name))
    con = sqlite3.connect("/count.db")
    try:
        return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t, _ in LABELS}
    finally:
        con.close()
        os.remove("/count.db")

def run(names):
    out = "/out/" + datetime.now().strftime("UserdataBackup_%Y-%m-%d_Fusion.jwlibrary")
    os.makedirs("/out", exist_ok=True)
    paths = [f"/in/{i}/{n}" for i, n in enumerate(names)]
    try:
        fusion.merge(*paths, out)
        total, sources = counts(out), [counts(p) for p in paths]
        with open(out + ".rapport.txt", encoding="utf-8") as f:
            stats, _, report = f.read().partition("\\n\\n")[2].partition("\\n\\n")
        conflicts = sum(int(l.rsplit(" : ", 1)[1]) for l in stats.splitlines() if l.startswith("conflit : "))
        with open(out, "rb") as f:
            data = f.read()
        # Gain par rapport à la sauvegarde la plus complète.
        best = max(sources, key=lambda s: s["Note"] + s["UserMark"])
        gain = [f"{n} {label if n > 1 else label.replace("marque-pages", "marque-page").removesuffix("s")}" for t, label in LABELS[:3] if (n := total[t] - best[t]) > 0]
        added = ("Par rapport à ta sauvegarde la plus complète, la fusion ajoute : " + ", ".join(gain) + "."
                 if gain else "Ta sauvegarde la plus complète contenait déjà toutes les notes, tous les surlignages "
                              "et tous les marque-pages.")
        return json.dumps(dict(name=os.path.basename(out), totals=[(l, total[t]) for t, l in LABELS],
                               added=added, conflicts=conflicts, report=report.strip())), data
    finally:
        shutil.rmtree("/in", ignore_errors=True)
        shutil.rmtree("/out", ignore_errors=True)
`;

const post = (type, extra) => self.postMessage({ type, ...extra });

const ready = (async () => {
  post("status", { text: "Chargement du moteur de fusion (environ 7 Mo la première fois)…" });
  const [py, script] = await Promise.all([
    loadPyodide(),
    fetch("./fusion_jwlibrary.py").then((r) => {
      if (!r.ok) throw new Error("script introuvable");
      return r.text();
    }),
  ]);
  py.FS.writeFile("/home/pyodide/fusion_jwlibrary.py", script);
  py.runPython(GLUE);
  post("status", { text: "" });
  return py;
})();
ready.catch(() => post("error", { text: "Le moteur de fusion n’a pas pu se charger. Vérifie ta connexion et recharge la page." }));

self.onmessage = async ({ data: input }) => {
  let py;
  try { py = await ready; } catch { return; }
  post("status", { text: "Fusion en cours…" });
  try {
    const names = input.map((f) => f.name.replace(/[/\\]/g, "_"));
    input.forEach((f, i) => {
      py.FS.mkdirTree(`/in/${i}`);
      py.FS.writeFile(`/in/${i}/${names[i]}`, f.bytes);
    });
    const run = py.globals.get("run");
    const pyNames = py.toPy(names);
    const result = run(pyNames);
    const [info, data] = result.toJs();
    [run, pyNames, result].forEach((p) => p.destroy());
    post("done", { ...JSON.parse(info), bytes: data });
  } catch (err) {
    const last = String(err.message ?? err).trim().split("\n").pop();
    const known = String(err.message ?? err).match(/SystemExit: ([\s\S]+)/);
    post("error", {
      text: known ? known[1].replace(/\/in\/\d\//g, "").trim()
        : /BadZipFile|KeyError|DatabaseError|JSONDecodeError/.test(last)
          ? "Un des fichiers est abîmé ou n’est pas une sauvegarde JW Library. Refais la sauvegarde et réessaie."
          : `La fusion a échoué (${last}). Tes fichiers d’origine sont intacts.`,
    });
  }
};
