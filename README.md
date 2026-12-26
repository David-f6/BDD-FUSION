# BDD-FUSION

Page web qui fusionne deux bases SQLite de même structure : on envoie les deux fichiers, on télécharge la base fusionnée. Les lignes en conflit avec une clé existante ne sont pas recopiées.

## Lancer

```bash
pip install flask
mkdir templates && cp index.html templates/
python script_bdd.py
```

Ouvre ensuite http://localhost:5000. La copie dans `templates/` est nécessaire, car Flask y cherche la page.
