# Journal des modifications

Le format suit [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/)
et le versionnage [SemVer](https://semver.org/lang/fr/).

## [Non publié]

Un ménage à la main a montré que le premier poste d'occupation échappait aux
quatre règles : les runs Playwright des worktrees, ignorés par Git et jamais
purgés, pesaient jusqu'à 13 Go dans un seul worktree et 21 Go au total.

### Ajouté

- **Cinquième règle de nettoyage, « Runs Playwright anciens »**, activée par
  défaut et désactivable comme les autres. Elle supprime les dossiers
  `e2e/test-results/runs/eventflow-playwright-*` de chaque worktree des dépôts
  listés dans les réglages, une fois passé le délai de conservation : 7 jours
  par défaut (3, 7, 14 ou 30 au choix), comptés depuis le dernier fichier
  modifié du run. En urgence, le délai descend à 3 jours, jamais sous l'âge
  minimal commun. La liste des dépôts est vide par défaut : la règle ne
  supprime rien tant qu'on n'y a pas inscrit un dépôt.
- **Ses garde-fous** : ceux des autres règles (rien d'ouvert, rien de modifié
  depuis moins que l'âge minimal), plus trois qui lui sont propres. La liste des
  worktrees vient de `git worktree list`, pas d'un motif de noms de dossiers ; un
  run n'est supprimé que si Git confirme qu'il l'ignore et n'y suit aucun
  fichier ; aucun lien symbolique n'est suivi sur le trajet. Si Git ne répond
  pas, rien n'est supprimé. `parallel`, `recipe` et `recipe-runs`, voisins dans
  `e2e/test-results`, ne sont jamais visés.
- Aperçu et rapport en ligne de commande : une ligne « Runs Playwright : gardés
  7 jours », et une raison « récent » pour les runs encore dans le délai.
- `config.example.json` : un fichier de réglages complet, aux valeurs par
  défaut, avec un chemin d'exemple pour la liste des dépôts.

## [2.2-linux] — 2026-12-06

### Ajouté

- **Version Linux** dans `linux/` : portage en Python 3 sans dépendance, service
  systemd utilisateur (`install.sh`) et commande `diskwatch`
  (`status`, `agents`, `scan`, `clean [--dry-run] [--urgent]`, `config`).
  Mêmes relevés, alertes, règles de nettoyage et garde-fous que la version macOS ;
  notifications par `notify-send`, fichiers ouverts lus dans `/proc`.
- **Suivi des sessions d'agents IA** (Linux) : Claude Code, Codex, Gemini CLI,
  Aider, OpenCode, Cursor Agent, Goose… détectés toutes les 30 s ; mesure du
  dossier de travail au début et à la fin, espace libre consommé pendant la
  session, alerte au-delà de 2 Go, journal `agents.jsonl`.
- **Icône dans la barre du haut** (Linux) : espace libre en clair, couleur selon
  la gravité, menu avec agents actifs, dossiers, rapport, mesure et nettoyage.
  StatusNotifierItem et Dbusmenu sur D-Bus, sans bibliothèque AppIndicator.
- **Tableau de bord** (Linux, GTK 4 + libadwaita), ouvert en plein écran :
  six indicateurs, grande courbe 6 h à 30 jours avec lecture au survol et
  sessions d'agents en bandes, agents actifs, dossiers, historique des sessions,
  aperçu du nettoyage dans la fenêtre. `diskwatch panel`.
- Dossiers surveillés par défaut : dossiers utilisateur localisés
  (« Téléchargements ») et dossiers de modèles d'IA locaux s'ils existent
  (`~/.ollama`, `~/.lmstudio`, `~/models`, `~/ia-lab`).
- **Extension GNOME Shell** (`linux/gnome-extension/`) : mini-jauge, espace libre
  et badge des agents actifs dans la barre du haut, et menu déroulant graphique
  (anneau, courbe avec sessions d'agents, variations, agents, dossiers,
  nettoyage). Remplace l'icône AppIndicator sous GNOME, dont le menu ne peut
  afficher que du texte et des icônes de 16 px.

## [2.2] — 2026-11-03

Le disque est tombé à 26 Go libres : le cache de compilation Go pesait 37 Go et
gagnait 4 Go par heure pendant les suites de tests, auxquels s'ajoutaient des
caches par revue et des restes de tests dans le dossier temporaire. DiskWatch
voyait le phénomène sans pouvoir y répondre ; il remplace désormais le script
shell provisoire qui s'en chargeait.

### Ajouté

- **Nettoyage automatique des restes des outils de dev et des agents IA**, en
  quatre règles activables séparément : caches de compilation (Go, staticcheck),
  restes temporaires de `/private/tmp` et du dossier temporaire, index
  `codebase-memory-mcp` dont le projet a disparu, et — désactivée par défaut —
  `node_modules` des projets inactifs.
- **Des garde-fous communs, non négociables.** Un candidat n'est jamais supprimé
  s'il est ouvert par un processus (un seul `lsof` par passage, dossiers
  ancêtres compris) ni s'il contient un fichier modifié depuis moins que l'âge
  minimal (12, 24, 48 h ou 7 jours). Si `lsof` échoue, rien n'est supprimé, aperçu
  compris. Un index orphelin n'est retenu que si le parcours du disque prouve
  l'absence du projet : un dossier illisible, ou un volume débranché, vaut
  « inconnu » et protège la base.
- **Déclenchements** : toutes les 6, 12 ou 24 h (premier passage deux minutes
  après le démarrage), et en urgence dès qu'un seuil d'espace faible est franchi
  ou qu'une chute rapide est signalée, au plus une fois par heure. En urgence,
  les caches se contentent de 3 h d'inactivité.
- **Panneau** : une ligne « Nettoyage » avec la date et le volume libéré du
  dernier passage, un bouton « Nettoyer » et un bouton « Arrêter » pendant un
  passage. Menu contextuel : « Nettoyer maintenant » (⌘N).
- **Onglet « Nettoyage »** dans les réglages : fréquence, âge minimal, une case
  par règle, listes de caches et de motifs éditables, racines de `node_modules`,
  et un aperçu qui chiffre le supprimable par règle et liste les 40 plus gros
  éléments sans rien supprimer.
- **Ligne de commande** : `DiskWatch --clean [--dry-run] [--urgent]` lance un
  passage et affiche un rapport texte, sans démarrer l'application.
- `cleanups.jsonl` : une ligne par passage réel (date, octets libérés, éléments,
  détail par règle), élaguée comme l'historique. Le rapport copié gagne une
  ligne « Nettoyage auto ».
- Notification à la fin d'un passage manuel ; un passage automatique ne notifie
  qu'à partir d'un Go libéré.

### Modifié

- `Config` reçoit neuf champs de nettoyage, tous décodés avec une valeur par
  défaut : un `config.json` de la 2.1 reste lisible sans être réécrit.
- `Store` mutualise la lecture, l'ajout et la réécriture des fichiers JSONL entre
  l'historique et le journal des nettoyages.
- `Fmt.bytes` choisit l'unité (o, Ko, Mo, Go) : « 291 Mo libérés » ne devient
  plus « 0,3 Go ».
- La fenêtre de réglages passe de 480 × 620 à 520 × 680 pt pour loger le
  cinquième onglet.
- Le README ne dit plus que DiskWatch « ne nettoie rien ».

## [2.1] — 2026-10-19

### Corrigé

- **L'aire du graphique débordait sur le reste du panneau.** `AreaMark(x:y:)`
  remplit depuis la courbe jusqu'à zéro. Sur une échelle resserrée — 160 à
  164 Go — le zéro se trouve très loin sous le cadre, et le dégradé recouvrait
  la liste des dossiers. L'aire reçoit désormais un `yStart` explicite calé sur
  le bas de l'échelle, et la zone de tracé est découpée (`chartPlotStyle`) pour
  absorber les dépassements de l'interpolation `catmullRom`.
- **Les projections s'affichaient en heures sans limite** : « saturation dans
  1511 h ». `Fmt.duration` connaît maintenant les jours et les mois, et
  `Trend.timeToFull` ne renvoie plus rien au-delà d'un an — extrapoler trois
  heures de relevés sur plus longtemps n'apprend rien.
- **L'axe du temps affichait l'heure sur les vues 7 et 30 jours**, ce qui donnait
  une colonne de « 00:00 ». Au-delà de 36 h, il affiche la date.
- **Les étiquettes des axes étaient illisibles** par-dessus le dégradé : passées
  de `.tertiary` à `.secondary`.
- **La fenêtre de réglages coupait son contenu.** Hauteur portée de 420 à 620 pt
  pour que les onglets Général et Alertes tiennent en entier.

### Modifié

- `TrendChart` découpé en sous-expressions : le vérificateur de types de Swift
  n'arrivait plus à traiter le corps de la vue dans un temps raisonnable.

## [2.0] — 2026-10-18

Réécriture complète. Le fichier unique de 860 lignes devient quinze fichiers
organisés en couches (`Support`, `Models`, `Core`, `App`, `UI`).

### Ajouté

- Panneau SwiftUI avec anneau de capacité, courbe Swift Charts commutable
  (24 h / 7 j / 30 j), variations à 1 h, 24 h et 7 jours, et liste des dossiers
  triés par croissance puis par taille.
- Fenêtre de réglages à quatre onglets, appliqués à chaud.
- Projection de saturation quand la pente est franchement négative.
- Mesure des dossiers annulable, avec barre de progression.
- Lancement à l'ouverture de session via `SMAppService`, avec repli LaunchAgent.
- Quatre formats d'icône de barre de menus.

### Modifié

- Les variations sous 50 Mo s'affichent en tiret : un « +0,0 Go » laissait croire
  à une mesure plus fine qu'elle ne l'est.
- Le classement des dossiers ignore les variations sous ce même seuil, sans quoi
  il paraissait aléatoire quand rien ne bougeait.
