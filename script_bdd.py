import sqlite3
import shutil
import os
from flask import Flask, request, render_template, send_file

app = Flask(__name__)
UPLOAD_FOLDER = "uploads"
MERGED_DB = "merged.db"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def merge_databases(db1_path, db2_path, merged_db_path):
    """Fusionne deux bases de données SQLite en évitant les doublons."""
    shutil.copy(db1_path, merged_db_path)
    conn_merged = sqlite3.connect(merged_db_path)
    cursor_merged = conn_merged.cursor()
    conn_source = sqlite3.connect(db2_path)
    cursor_source = conn_source.cursor()
    cursor_source.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = [row[0] for row in cursor_source.fetchall()]
    for table in tables:
        cursor_source.execute(f"PRAGMA table_info({table});")
        columns = [row[1] for row in cursor_source.fetchall()]
        columns_list = ", ".join(columns)
        placeholders = ", ".join(["?" for _ in columns])
        query = f"""
        INSERT OR IGNORE INTO {table} ({columns_list})
        SELECT {columns_list} FROM db2.{table};
        """
        cursor_merged.execute("ATTACH DATABASE ? AS db2;", (db2_path,))
        cursor_merged.execute(query)
        cursor_merged.execute("DETACH DATABASE db2;")
    conn_merged.commit()
    conn_merged.close()
    conn_source.close()

@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        file1 = request.files["db1"]
        file2 = request.files["db2"]
        if file1 and file2:
            db1_path = os.path.join(UPLOAD_FOLDER, file1.filename)
            db2_path = os.path.join(UPLOAD_FOLDER, file2.filename)
            file1.save(db1_path)
            file2.save(db2_path)
            merge_databases(db1_path, db2_path, MERGED_DB)
            return send_file(MERGED_DB, as_attachment=True)
    return render_template("index.html")

if __name__ == "__main__":
    app.run(debug=True)