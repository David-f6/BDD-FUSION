# fusion-jwl

Réunit deux sauvegardes JW Library (`.jwlibrary`) en une seule : notes, surlignages, étiquettes, marque-pages, champs remplis et listes de lecture.

**À essayer ici : [fusion.dfeix.fr](https://fusion.dfeix.fr)**

![Page d'accueil de fusion-jwl](docs/apercu.png)

JW Library ne sait que remplacer les données d'un appareil par une sauvegarde. Quand on prend des notes sur un téléphone et sur une tablette, restaurer l'une efface l'autre. Cet outil fabrique une sauvegarde qui contient les deux.

## Vie privée

La fusion se fait dans le navigateur. Le script Python tourne sur l'appareil grâce à [Pyodide](https://pyodide.org), et les sauvegardes ne sont jamais envoyées à un serveur.

## Règles de fusion

La sauvegarde la plus récente sert de base, l'autre y est ajoutée.

| Conflit | Ce qui est gardé |
|---|---|
| Note modifiée des deux côtés | La version la plus récente. Si les dates ne permettent pas de trancher, celle de la base |
| Surlignages qui se chevauchent | Celui de la base, l'autre est réduit au reste du passage |
| Marque-pages | Les deux, dans la limite de 10 par publication |
| Champ rempli différemment | La réponse de la base, sauf si elle est vide |

Tout ce qui est écarté est listé dans un rapport. Avant d'écrire le fichier, le script vérifie l'intégrité de la base et que chaque élément de la deuxième sauvegarde a sa place dans le résultat.

Un élément supprimé sur un seul appareil réapparaît. Garde toujours tes deux sauvegardes d'origine.

## Utiliser en ligne de commande

Avec Python 3, sans dépendance :

```bash
python3 site/fusion_jwlibrary.py A.jwlibrary B.jwlibrary -o Fusion.jwlibrary
```

## Lancer la page chez soi

Pyodide (environ 13 Mo) n'est pas dans le dépôt. Pour l'installer puis ouvrir la page :

```bash
npm pack pyodide@314.0.8
mkdir -p site/pyodide
tar -xzf pyodide-314.0.8.tgz -C site/pyodide --strip-components=1
python3 -m http.server 8000 --directory site
```

Ouvre ensuite http://localhost:8000.

## Organisation

| Dossier | Contenu |
|---|---|
| `site/` | L'application en ligne : la page, le worker qui charge Pyodide et `fusion_jwlibrary.py`, qui fait la fusion |
| `prototype/` | La première version, BDD-FUSION : un serveur Flask qui fusionne deux bases SQLite. Gardée pour l'historique |

---

Outil personnel, non officiel, sans lien avec les éditeurs de JW Library.
