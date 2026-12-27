# Prototype : BDD-FUSION

Première version du projet, remplacée par l'application du dossier `site/`. On envoie deux bases SQLite de même structure et on télécharge la base fusionnée.

Ses limites : une base JW Library récente est refusée, car elle interdit d'insérer dans certaines tables. Et une ligne dont la clé existe déjà dans la première base n'est pas recopiée, même si son contenu est différent. La version actuelle compare le contenu et refait les identifiants.

À lancer sur son propre ordinateur seulement : le serveur tourne en mode débogage et garde les fichiers envoyés dans `uploads/`.

```bash
cd prototype
pip install -r requirements.txt
python script_bdd.py
```

Ouvre ensuite http://localhost:5000.
