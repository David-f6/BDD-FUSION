#!/usr/bin/env python3
"""Fusionne deux sauvegardes JW Library (.jwlibrary) en une seule.

Usage : python3 fusion_jwlibrary.py A.jwlibrary B.jwlibrary -o Fusion.jwlibrary

Les fichiers d'entrée ne sont jamais modifiés. La sauvegarde la plus récente sert
de base ; les données de l'autre y sont ajoutées. Règles en cas de conflit :
  - note modifiée des deux côtés : la version la plus récente gagne ;
  - surlignages qui se chevauchent : celui de la base est gardé, l'autre est
    réduit à la partie non couverte ;
  - marque-page : premier emplacement libre (10 par publication) ;
  - champ de saisie : la base gagne, sauf si elle est vide.
Tout ce qui a été écarté est écrit dans <sortie>.rapport.txt.
Aucune dépendance hors bibliothèque standard.
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

DB = "userData.db"
MIN_SCHEMA = 14
INF = 1 << 60


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Backup:
    def __init__(self, path, workdir, tag):
        self.path = path
        with zipfile.ZipFile(path) as z:
            self.files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
        self.manifest = json.loads(self.files.pop("manifest.json").decode("utf-8-sig"))
        self.db_path = os.path.join(workdir, f"{tag}.db")
        with open(self.db_path, "wb") as f:
            f.write(self.files.pop(self.manifest["userDataBackup"].get("databaseName", DB)))
        self.con = sqlite3.connect(self.db_path)
        self.con.row_factory = sqlite3.Row
        self.schema = self.manifest["userDataBackup"]["schemaVersion"]
        self.modified = self.con.execute("SELECT max(LastModified) FROM LastModified").fetchone()[0] or ""
        if self.schema < MIN_SCHEMA:
            sys.exit(f"{path} : schéma v{self.schema} trop ancien (minimum v{MIN_SCHEMA}). "
                     "Mets JW Library à jour sur cet appareil et refais la sauvegarde.")

    def rows(self, table, order=None):
        return self.con.execute(f'SELECT * FROM "{table}"' + (f" ORDER BY {order}" if order else "")).fetchall()

    def columns(self, table):
        return [r[1] for r in self.con.execute(f'PRAGMA table_info("{table}")')]


def time_range(text):
    """Instant UTC (min, max) d'une date JW Library.

    Certains iPhone écrivent l'heure sur 12 h sans AM/PM ("T6:22:23+0100") :
    l'instant réel est alors connu à 12 h près, d'où un intervalle.
    """
    m = re.fullmatch(r"(\d{4}-\d\d-\d\d)T(\d{1,2}):(\d\d):(\d\d)(?:\.\d+)?(Z|[+-]\d\d:?\d\d)?", text or "")
    if not m:
        return None
    day, hour, minute, sec, zone = m.groups()
    t = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    t += timedelta(minutes=int(minute), seconds=int(sec))
    if zone and zone != "Z":
        digits = zone[1:].replace(":", "")
        shift = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        t += -shift if zone[0] == "+" else shift
    h = int(hour)
    ambiguous = len(hour) == 1 or (10 <= h <= 12 and bool(re.fullmatch(r"[+-]\d{4}", zone or "")))
    if ambiguous:
        low = t + timedelta(hours=h % 12)
        return low, low + timedelta(hours=12)
    t += timedelta(hours=h)
    return t, t


def is_newer(a, b):
    """Vrai seulement si la date a est postérieure à b avec certitude."""
    ra, rb = time_range(a), time_range(b)
    return bool(ra and rb and ra[0] > rb[1])


def subtract(segment, holes):
    """Retire de segment [a, b] (bornes incluses) les intervalles holes."""
    parts = [segment]
    for c, d in holes:
        rest = []
        for a, b in parts:
            if d < a or c > b:
                rest.append((a, b))
                continue
            if a < c:
                rest.append((a, c - 1))
            if d < b:
                rest.append((d + 1, b))
        parts = rest
    return parts


class Merger:
    def __init__(self, base, other):
        self.base, self.other = base, other
        self.db, self.src = base.con, other.con
        self.stats, self.report = Counter(), []
        self.loc, self.mark, self.note, self.tag, self.item, self.media, self.path = ({} for _ in range(7))

    def insert(self, table, row, **override):
        """Copie une ligne en laissant SQLite attribuer un nouvel identifiant."""
        data = {k: row[k] for k in row.keys()}
        data.update(override)
        cols = [c for c in self.base.columns(table) if c in data]
        cur = self.db.execute(
            f'INSERT INTO "{table}" ({",".join(cols)}) VALUES ({",".join("?" * len(cols))})',
            [data[c] for c in cols])
        self.stats[f"{table} : ajoutés"] += 1
        return cur.lastrowid

    def log(self, kind, text):
        self.stats[f"conflit : {kind}"] += 1
        self.report.append(f"[{kind}] {text}")

    def where(self, loc_id):
        r = self.db.execute("SELECT * FROM Location WHERE LocationId IS ?", (loc_id,)).fetchone()
        if not r:
            return "sans emplacement"
        parts = [r["Title"], r["KeySymbol"]]
        if r["BookNumber"]:
            parts.append(f"livre {r['BookNumber']} chap. {r['ChapterNumber']}")
        if r["DocumentId"]:
            parts.append(f"doc {r['DocumentId']}")
        return " / ".join(str(p) for p in parts if p)

    def run(self):
        for step in (self.locations, self.marks, self.notes, self.tags, self.medias, self.playlist_items,
                     self.tag_maps, self.bookmarks, self.inputs):
            step()

    # -- Emplacements -----------------------------------------------------
    @staticmethod
    def loc_key(r):
        k = r.keys()
        return (r["BookNumber"] or None, r["ChapterNumber"] or None, r["DocumentId"] or None, r["Track"],
                r["IssueTagNumber"] or 0, r["KeySymbol"] or None, r["MepsLanguage"], r["Type"],
                (r["Specialty"] if "Specialty" in k else None) or None,
                (r["Edition"] if "Edition" in k else None) or None)

    def locations(self):
        known = {}
        for r in self.base.rows("Location", "LocationId"):
            known.setdefault(self.loc_key(r), r["LocationId"])
        for r in self.other.rows("Location", "LocationId"):
            key = self.loc_key(r)
            target = known.get(key)
            if target is None:
                try:
                    target = self.insert("Location", r, LocationId=None)
                except sqlite3.IntegrityError:
                    # Même chapitre au sens de la contrainte UNIQUE de la base.
                    hit = self.db.execute(
                        "SELECT LocationId FROM Location WHERE BookNumber=? AND ChapterNumber=? AND KeySymbol=? "
                        "AND MepsLanguage=? AND Type=?",
                        (r["BookNumber"], r["ChapterNumber"], r["KeySymbol"], r["MepsLanguage"], r["Type"])).fetchone()
                    if not hit:
                        raise
                    target = hit[0]
                known[key] = target
            elif r["Title"]:
                self.db.execute("UPDATE Location SET Title=? WHERE LocationId=? AND ifnull(Title,'')=''",
                                (r["Title"], target))
            self.loc[r["LocationId"]] = target

    # -- Surlignages ------------------------------------------------------
    @staticmethod
    def ranges_by_mark(backup):
        out = defaultdict(list)
        for r in backup.rows("BlockRange", "BlockRangeId"):
            out[r["UserMarkId"]].append(r)
        return out

    @staticmethod
    def span(r):
        return (0 if r["StartToken"] is None else r["StartToken"], INF if r["EndToken"] is None else r["EndToken"])

    def marks(self):
        base_ranges, new_ranges = self.ranges_by_mark(self.base), self.ranges_by_mark(self.other)
        base_marks = {r["UserMarkId"]: r for r in self.base.rows("UserMark")}
        by_guid = {r["UserMarkGuid"].lower(): i for i, r in base_marks.items()}

        def shape(ranges):
            return sorted((r["BlockType"], r["Identifier"], *self.span(r)) for r in ranges)

        covered = defaultdict(list)
        for mid, ranges in base_ranges.items():
            for r in ranges:
                covered[base_marks[mid]["LocationId"], r["BlockType"], r["Identifier"]].append((*self.span(r), mid))

        for m in self.other.rows("UserMark", "UserMarkId"):
            old, loc, ranges = m["UserMarkId"], self.loc[m["LocationId"]], new_ranges[m["UserMarkId"]]
            twin = by_guid.get(m["UserMarkGuid"].lower())
            if twin is not None:
                self.mark[old] = twin
                self.stats["UserMark : communs"] += 1
                if base_marks[twin]["ColorIndex"] != m["ColorIndex"]:
                    self.log("couleur", f"{self.where(loc)} : couleur {base_marks[twin]['ColorIndex']} gardée, "
                                        f"{m['ColorIndex']} écartée")
                if shape(base_ranges[twin]) != shape(ranges):
                    self.log("étendue de surlignage", f"{self.where(loc)} : étendue de la base gardée")
                continue
            kept, overlap = [], Counter()
            for r in ranges:
                a, b = self.span(r)
                hits = [(c, d, mid) for c, d, mid in covered[loc, r["BlockType"], r["Identifier"]]
                        if c <= b and a <= d]
                for c, d, mid in hits:
                    overlap[mid] += min(b, d) - max(a, c) + 1
                kept += [(r, s, e) for s, e in subtract((a, b), [(c, d) for c, d, _ in hits])]
            if overlap:
                main = overlap.most_common(1)[0][0]
                if base_marks[main]["ColorIndex"] != m["ColorIndex"]:
                    self.log("couleur", f"{self.where(loc)} : passage commun en couleur "
                                        f"{base_marks[main]['ColorIndex']}, {m['ColorIndex']} écartée")
                if not kept:
                    self.mark[old] = main
                    self.stats["UserMark : déjà couverts"] += 1
                    continue
                self.stats["UserMark : réduits à la partie non couverte"] += 1
            new = self.mark[old] = self.insert("UserMark", m, UserMarkId=None, LocationId=loc)
            for r, s, e in kept:
                a, b = self.span(r)
                self.insert("BlockRange", r, BlockRangeId=None, UserMarkId=new,
                            StartToken=r["StartToken"] if s == a else s, EndToken=r["EndToken"] if e == b else e)

    # -- Notes ------------------------------------------------------------
    def notes(self):
        def text(r):
            return (r["Title"] or "", r["Content"] or "")

        by_guid, by_text = {}, {}
        for r in self.base.rows("Note", "NoteId"):
            by_guid[r["Guid"].lower()] = r
            if any(text(r)):
                by_text[r["LocationId"], r["BlockType"], r["BlockIdentifier"], text(r)] = r["NoteId"]
        for n in self.other.rows("Note", "NoteId"):
            loc = self.loc.get(n["LocationId"])
            links = dict(LocationId=loc, UserMarkId=self.mark.get(n["UserMarkId"]))
            twin = by_guid.get(n["Guid"].lower())
            if twin is None:
                same = by_text.get((loc, n["BlockType"], n["BlockIdentifier"], text(n)))
                if same is not None:
                    self.note[n["NoteId"]] = same
                    self.stats["Note : doublons exacts ignorés"] += 1
                else:
                    self.note[n["NoteId"]] = self.insert("Note", n, NoteId=None, **links)
                continue
            self.note[n["NoteId"]] = twin["NoteId"]
            self.stats["Note : communes"] += 1
            if text(twin) == text(n):
                continue
            use_new = is_newer(n["LastModified"], twin["LastModified"])
            if use_new:
                self.db.execute(
                    "UPDATE Note SET Title=?, Content=?, LastModified=?, LocationId=?, UserMarkId=?, BlockType=?, "
                    "BlockIdentifier=? WHERE NoteId=?",
                    (n["Title"], n["Content"], n["LastModified"], loc, links["UserMarkId"], n["BlockType"],
                     n["BlockIdentifier"], twin["NoteId"]))
            lost = twin if use_new else n
            self.log("note", f"{self.where(loc)} : version écartée ({lost['LastModified']})\n"
                             f"    Titre : {lost['Title'] or ''}\n    Texte : "
                             + (lost["Content"] or "").replace("\n", "\n      "))

    # -- Étiquettes, favoris, listes de lecture ---------------------------
    def tags(self):
        known = {(r["Type"], r["Name"]): r["TagId"] for r in self.base.rows("Tag")}
        for t in self.other.rows("Tag", "TagId"):
            key = (t["Type"], t["Name"])
            # Les favoris (type 0) forment une étiquette unique, quel que soit son nom.
            hit = known.get(key) or next((i for (ty, _), i in known.items() if ty == 0 == t["Type"]), None)
            self.tag[t["TagId"]] = hit or self.insert("Tag", t, TagId=None)

    def medias(self):
        files = self.base.files
        by_hash = {sha256(files[r["FilePath"]]): r for r in self.base.rows("IndependentMedia")
                   if r["FilePath"] in files}
        used = {r["FilePath"] for r in self.base.rows("IndependentMedia")} | set(files) | {DB, "manifest.json"}
        for r in self.other.rows("IndependentMedia"):
            path, data = r["FilePath"], self.other.files.get(r["FilePath"])
            twin = by_hash.get(sha256(data)) if data is not None else None
            if twin is not None:
                self.media[r["IndependentMediaId"]], self.path[path] = twin["IndependentMediaId"], twin["FilePath"]
                continue
            new = path
            stem, ext = os.path.splitext(path)
            i = 1
            while new in used:
                new, i = f"{stem}_{i}{ext}", i + 1
            used.add(new)
            if data is None:
                self.log("média", f"fichier absent de la sauvegarde d'origine : {path}")
            else:
                files[new] = data
            self.path[path] = new
            self.media[r["IndependentMediaId"]] = self.insert("IndependentMedia", r, IndependentMediaId=None,
                                                              FilePath=new)
        for name, data in self.other.files.items():
            if name not in self.path:
                files.setdefault(name, data)

    def playlist_items(self):
        def signatures(backup, loc, media, path, tag):
            """Contenu complet de chaque élément, exprimé avec les identifiants de la base."""
            sig = defaultdict(list)
            for r in backup.rows("PlaylistItemLocationMap"):
                sig[r["PlaylistItemId"]].append(("L", loc(r["LocationId"]), r["MajorMultimediaType"]))
            for r in backup.rows("PlaylistItemIndependentMediaMap"):
                sig[r["PlaylistItemId"]].append(("M", media(r["IndependentMediaId"]), r["DurationTicks"]))
            for r in backup.rows("PlaylistItemMarker"):
                sig[r["PlaylistItemId"]].append(("K", r["StartTimeTicks"], r["DurationTicks"]))
            tags = defaultdict(set)
            for r in backup.rows("TagMap"):
                if r["PlaylistItemId"] is not None:
                    tags[r["PlaylistItemId"]].add(tag(r["TagId"]))
            return {r["PlaylistItemId"]: (r["Label"], r["StartTrimOffsetTicks"], r["EndTrimOffsetTicks"],
                                          r["EndAction"], path(r["ThumbnailFilePath"]),
                                          tuple(sorted(sig[r["PlaylistItemId"]])),
                                          frozenset(tags[r["PlaylistItemId"]]))
                    for r in backup.rows("PlaylistItem")}

        def same(x):
            return x

        known = {s: i for i, s in signatures(self.base, same, same, same, same).items()}
        mine = signatures(self.other, self.loc.get, self.media.get, self.path.get, self.tag.get)
        accuracy = {r["Description"]: r["PlaylistItemAccuracyId"] for r in self.base.rows("PlaylistItemAccuracy")}
        acc_map = {r["PlaylistItemAccuracyId"]: accuracy.get(r["Description"])
                   or self.insert("PlaylistItemAccuracy", r, PlaylistItemAccuracyId=None)
                   for r in self.other.rows("PlaylistItemAccuracy")}
        fresh = {}
        for r in self.other.rows("PlaylistItem", "PlaylistItemId"):
            old = r["PlaylistItemId"]
            if mine[old] in known:
                self.item[old] = known[mine[old]]
                continue
            fresh[old] = self.item[old] = self.insert(
                "PlaylistItem", r, PlaylistItemId=None, Accuracy=acc_map[r["Accuracy"]],
                ThumbnailFilePath=self.path.get(r["ThumbnailFilePath"]))
        for table, col, ids in (("PlaylistItemLocationMap", "LocationId", self.loc),
                                ("PlaylistItemIndependentMediaMap", "IndependentMediaId", self.media)):
            for r in self.other.rows(table):
                if r["PlaylistItemId"] in fresh:
                    self.insert(table, r, PlaylistItemId=fresh[r["PlaylistItemId"]], **{col: ids[r[col]]})
        markers = {}
        for r in self.other.rows("PlaylistItemMarker"):
            if r["PlaylistItemId"] in fresh:
                markers[r["PlaylistItemMarkerId"]] = self.insert(
                    "PlaylistItemMarker", r, PlaylistItemMarkerId=None, PlaylistItemId=fresh[r["PlaylistItemId"]])
        for table in ("PlaylistItemMarkerBibleVerseMap", "PlaylistItemMarkerParagraphMap"):
            for r in self.other.rows(table):
                if r["PlaylistItemMarkerId"] in markers:
                    self.insert(table, r, PlaylistItemMarkerId=markers[r["PlaylistItemMarkerId"]])

    def tag_maps(self):
        cols = (("NoteId", self.note), ("LocationId", self.loc), ("PlaylistItemId", self.item))
        seen = {(r["TagId"], c, r[c]) for r in self.base.rows("TagMap") for c, _ in cols if r[c] is not None}
        last = dict(self.db.execute("SELECT TagId, max(Position) FROM TagMap GROUP BY TagId").fetchall())
        for r in self.other.rows("TagMap", "TagId, Position"):
            tag = self.tag[r["TagId"]]
            col, ids = next((c, ids) for c, ids in cols if r[c] is not None)
            target = ids[r[col]]
            if (tag, col, target) in seen:
                continue
            seen.add((tag, col, target))
            last[tag] = last.get(tag, -1) + 1
            self.insert("TagMap", r, TagMapId=None, TagId=tag, Position=last[tag], **{col: target})

    # -- Marque-pages et champs de saisie ---------------------------------
    def bookmarks(self):
        slots, seen = defaultdict(set), set()
        for r in self.base.rows("Bookmark"):
            slots[r["PublicationLocationId"]].add(r["Slot"])
            seen.add((r["PublicationLocationId"], r["LocationId"], r["BlockType"], r["BlockIdentifier"]))
        for r in self.other.rows("Bookmark", "PublicationLocationId, Slot"):
            pub, loc = self.loc[r["PublicationLocationId"]], self.loc[r["LocationId"]]
            if (pub, loc, r["BlockType"], r["BlockIdentifier"]) in seen:
                continue
            slot = next((s for s in (r["Slot"], *range(10)) if s not in slots[pub]), None)
            if slot is None:
                self.log("marque-page", f"{self.where(pub)} : 10 emplacements déjà pris, "
                                        f"« {r['Title']} » ({r['Snippet'] or ''}) non repris")
                continue
            slots[pub].add(slot)
            self.insert("Bookmark", r, BookmarkId=None, LocationId=loc, PublicationLocationId=pub, Slot=slot)

    def inputs(self):
        known = {(r["LocationId"], r["TextTag"]): r["Value"] for r in self.base.rows("InputField")}
        for r in self.other.rows("InputField"):
            key = (self.loc[r["LocationId"]], r["TextTag"])
            if key not in known:
                known[key] = r["Value"]
                self.insert("InputField", r, LocationId=key[0])
            elif known[key] != r["Value"] and r["Value"].strip():
                if not known[key].strip():
                    self.db.execute("UPDATE InputField SET Value=? WHERE LocationId=? AND TextTag=?",
                                    (r["Value"], *key))
                else:
                    self.log("champ de saisie", f"{self.where(key[0])} [{r['TextTag']}] : version écartée\n    "
                                                + r["Value"].replace("\n", "\n    "))


def check(merger):
    db, src = merger.db, merger.src
    errors = [str(tuple(r)) for r in db.execute("PRAGMA foreign_key_check")]
    if (state := db.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
        errors.append(state)
    for table, ids in (("Location", merger.loc), ("UserMark", merger.mark), ("Note", merger.note),
                       ("Tag", merger.tag), ("PlaylistItem", merger.item), ("IndependentMedia", merger.media)):
        present = {r[0] for r in db.execute(f"SELECT {table}Id FROM {table}")}
        for (i,) in src.execute(f"SELECT {table}Id FROM {table}"):
            if ids.get(i) not in present:
                errors.append(f"{table} {i} perdu")
    if errors:
        sys.exit("Vérification échouée, aucun fichier écrit :\n" + "\n".join(errors[:20]))


def merge(path_a, path_b, out):
    if os.path.exists(out) and any(os.path.samefile(out, p) for p in (path_a, path_b)):
        sys.exit("Le fichier de sortie doit être différent des fichiers d'entrée.")
    with tempfile.TemporaryDirectory() as tmp:
        base, other = sorted((Backup(path_a, tmp, "a"), Backup(path_b, tmp, "b")),
                             key=lambda b: (b.schema, b.modified), reverse=True)
        merger = Merger(base, other)
        if base.schema != other.schema:
            merger.report.append(f"Schémas différents (v{base.schema} et v{other.schema}) : "
                                 f"la base est la sauvegarde au schéma le plus récent.")
        with base.con:
            merger.run()
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            base.con.execute("UPDATE LastModified SET LastModified=?", (now,))
        check(merger)
        base.con.close()
        other.con.close()
        with open(base.db_path, "rb") as f:
            data = f.read()
        manifest = base.manifest
        manifest["name"], manifest["creationDate"] = os.path.basename(out), now
        manifest["userDataBackup"].update(lastModifiedDate=now, hash=sha256(data), databaseName=DB)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
            z.writestr(DB, data)
            for name, content in base.files.items():
                z.writestr(name, content)
    lines = [f"Base   : {os.path.basename(base.path)} (modifiée le {base.modified})",
             f"Ajouts : {os.path.basename(other.path)} (modifiée le {other.modified})", ""]
    lines += [f"{k} : {v}" for k, v in sorted(merger.stats.items())]
    summary = "\n".join(lines)
    with open(out + ".rapport.txt", "w", encoding="utf-8") as f:
        f.write(summary + "\n\n" + "\n".join(merger.report) + "\n")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Fusionne deux sauvegardes JW Library.")
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("-o", "--output", default="Fusion.jwlibrary")
    args = ap.parse_args()
    print(merge(args.a, args.b, args.output))
