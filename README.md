# ELBM PREDICT — site web de pronostics football

Projet web : interface HTML/CSS/JavaScript, serveur Python FastAPI et navigateur automatisé Playwright. Le scraper lit les informations rendues et visibles sur la page Winner.bet fournie : `https://winner.bet/en/sportsbook/upcoming`.

## 1. Prérequis
- Windows 10/11 (ou Linux/macOS)
- Python 3.10 ou plus récent
- Connexion Internet

## 2. Installation Windows
1. Décompresse `ELBM_PREDICT.zip`.
2. Ouvre le dossier `ELBM_PREDICT`.
3. Double-clique sur `run_windows.bat`.
4. Au premier lancement, le script crée l'environnement Python, installe les dépendances et Chromium.
5. Ouvre `http://127.0.0.1:8000` dans Chrome/Edge.
6. Clique sur **Actualiser les matchs**.

Si Windows ne reconnaît pas `py`, installe Python depuis python.org en cochant "Add Python to PATH", puis relance le fichier.

## 3. Configuration
Copie `.env.example` vers `.env` (le script Windows le fait automatiquement). Paramètres :
- `WINNER_UPCOMING_URL` : URL Winner.bet à consulter.
- `HEADLESS=true` : navigateur invisible. Mets `false` pour voir Chromium pendant le diagnostic.
- `NAVIGATION_WAIT_MS=7000` : attente après le chargement.
- `EVENT_CARD_SELECTOR` : sélecteur CSS des blocs de matchs, si l'heuristique automatique ne les détecte pas.
- `SOCCER_BUTTON_SELECTOR` : sélecteur CSS du filtre Soccer/Football si le clic automatique ne fonctionne pas.

## 4. Diagnostic du scraper
- `http://127.0.0.1:8000/api/debug-info` montre le texte réellement rendu par la page.
- `http://127.0.0.1:8000/api/status` montre le dernier passage.
- `http://127.0.0.1:8000/api/matches` renvoie les données collectées.
- `http://127.0.0.1:8000/docs` ouvre la documentation de l'API locale.

La page Winner.bet est dynamique. Les classes HTML, libellés, filtres, fenêtres de consentement ou formats de cote peuvent évoluer. Le scraper inclut une détection générique, mais aucun sélecteur universel ne peut garantir une extraction exacte sans inspecter le DOM effectivement rendu dans le navigateur. Si aucun match n'est détecté, ouvre `/api/debug-info`, puis renseigne les sélecteurs CSS adaptés dans `.env`. Ne désactive pas les protections du site et ne contourne ni authentification, ni CAPTCHA, ni limitation technique.

## 5. Méthode de classement
Le classement est basé sur les cotes visibles :
- probabilité brute implicite = `1 / cote`;
- lorsque toutes les issues d'un même marché sont détectées, les probabilités sont normalisées pour approximer le retrait de la marge du bookmaker;
- la sélection affichée est l'issue avec la probabilité implicite normalisée la plus élevée parmi les marchés détectés.

**Limite importante :** cette première version ne dispose pas encore de statistiques indépendantes (forme, blessures, compositions, historique, xG). Elle classe donc les prix du bookmaker et ne peut pas affirmer qu'une sélection a une vraie probabilité de réussite de ce pourcentage. Les cotes peuvent changer. Un pronostic n'est jamais garanti.

## 6. Lancement manuel
```bash
python -m venv .venv
.venv\\Scripts\\activate
pip install -r requirements.txt
python -m playwright install chromium
uvicorn app.main:app --reload
```

## 7. Production
Pour rendre le site accessible au public, déploie le backend sur un serveur HTTPS. Ne mets jamais les identifiants ou secrets du serveur dans le JavaScript du navigateur. Ajoute ensuite une authentification administrateur, des limites de fréquence, des sauvegardes et une politique de conservation des données. Ce projet ne place aucun pari et ne se connecte à aucun compte joueur.


## 8. Hébergement Internet (Docker)
Le projet inclut un `Dockerfile` basé sur l'image officielle Playwright pour que Chromium et ses dépendances système soient présents sur le serveur.

### Déploiement conseillé : Railway
1. Crée un compte GitHub et un dépôt privé nommé `elbm-predict`.
2. Téléverse tous les fichiers de ce dossier dans le dépôt (y compris `Dockerfile`).
3. Crée un compte Railway et connecte GitHub.
4. Dans Railway, crée un projet puis choisis **Deploy from GitHub repo** et sélectionne `elbm-predict`.
5. Railway détecte le Dockerfile et construit le conteneur.
6. Dans le service, ouvre **Variables** et ajoute :
   - `HEADLESS=true`
   - `DATABASE_PATH=data/elbm_predict.db`
   - `WINNER_UPCOMING_URL=https://winner.bet/en/sportsbook/upcoming`
7. Dans **Volumes**, crée un volume monté sur `/app/data` pour conserver la base SQLite après les redéploiements.
8. Dans **Settings / Networking**, génère un domaine public HTTPS.
9. Ouvre le domaine depuis ton téléphone.

Railway déploie les services depuis GitHub, prend en charge Docker et permet d'ajouter des volumes persistants. Consulte la documentation officielle : https://docs.railway.com/build-deploy et https://docs.railway.com/volumes.

### Alternative : Render
Le fichier `render.yaml` déclare un service Docker et un disque persistant. Connecte le dépôt GitHub à Render et déploie le Blueprint. Le disque persistant Render nécessite une offre payante. Voir https://render.com/docs/docker et https://render.com/docs/disks.

### Attention avant une utilisation publique
- Le domaine public rendra le site accessible à d'autres personnes. Cette version n'a pas encore de compte administrateur ni de protection contre les demandes répétées du scraper. Ne la diffuse pas largement avant d'ajouter une authentification et une limitation de fréquence.
- SQLite doit rester dans le volume persistant `/app/data`.
- Le scraper actuel est une première extraction heuristique : valide la détection réelle des rencontres et des marchés après déploiement.
- Aucun pari n'est placé automatiquement.
