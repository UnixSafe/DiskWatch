<div align="center">

<img src="docs/icon.png" alt="DiskWatch" width="112">

# DiskWatch

<sub>**Français** · [English](README.en.md)</sub>

**Surveillance de l'espace disque — barre de menus macOS, service Linux.**

<sub>Traque ce que les agents IA laissent derrière eux — builds, caches,
environnements virtuels, dossiers temporaires — et alerte dès qu'un dossier
se met à gonfler.</sub>

[![macOS 14+](https://img.shields.io/badge/macOS-14%2B-000000?logo=apple&logoColor=white)](https://www.apple.com/macos/)
[![Linux](https://img.shields.io/badge/Linux-systemd-FCC624?logo=linux&logoColor=black)](linux/)
[![Swift 6](https://img.shields.io/badge/Swift-6-F05138?logo=swift&logoColor=white)](https://swift.org)
[![Sans dépendance](https://img.shields.io/badge/d%C3%A9pendances-aucune-2ea44f)](#architecture)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

<img src="docs/motion.gif" alt="DiskWatch en mouvement" width="680">

<sub>Illustration animée. Les captures de l'interface réelle sont plus bas.</sub>

</div>

---

Un disque ne se remplit presque jamais d'un coup. Il se remplit par un dossier
de build oublié, un cache qui ne se purge pas, une image Docker de plus. Quand
l'avertissement de macOS arrive, il est trop tard pour savoir **qui** a pris la
place.

## Pourquoi maintenant

Depuis que des agents IA écrivent du code sur nos machines, ce phénomène a
changé d'échelle.

Une session d'agent installe des dépendances, compile, met en cache, crée un
environnement virtuel, lance un navigateur de test, ouvre un dossier temporaire
— puis se termine. Ce qu'elle a posé reste. Les artefacts sont souvent
`gitignore`-és, donc invisibles à `git status`. Ils sont éparpillés sous
`~/.cache`, `/var/folders`, `node_modules`, `.venv`, `target`, `dist`. Et
personne ne les a décidés : aucun fichier ne paraît coupable, mais le disque
fond.

Quelques relevés faits sur la machine de développement, un poste où plusieurs
agents travaillent en parallèle :

| Constat | Mesure |
|---|---|
| Dossiers de build cumulés | **93,4 Go** répartis sur 26 007 dossiers |
| Environnements virtuels cassés, dont le projet avait été déplacé | 8 pour **8,6 Go** |
| Clones de signature d'un navigateur, laissés par une suite de tests | **1 715** clones, **3,3 millions d'inodes** |
| Dossiers de travail temporaires jamais nettoyés | **14 Go** sous `/var/folders` |
| Caches d'outils et de modèles | **23,9 Go** sous `~/.cache` |

Le cas des clones de signature mérite un mot, parce qu'il illustre bien le
problème : une configuration Playwright avec `channel: 'chrome'` lançait le
Chrome installé au lieu du Chromium embarqué. macOS fabrique un clone APFS du
bundle à chaque lancement et ne le nettoie jamais. Deux jours de tests ont
produit 1 715 clones — soit 30 % des inodes du volume, et une lenteur générale
de tous les outils d'analyse disque. Aucun outil de nettoyage classique ne
regarde là.

DiskWatch commence par **tracer** : il relève l'espace libre toutes les cinq
minutes, mesure les dossiers que vous lui désignez, et vous prévient au moment
où l'un d'eux grossit — pas trois semaines plus tard. À vous de décider ce qui
part, sauf pour une courte liste de restes qui se régénèrent seuls : ceux-là,
depuis la 2.2, il les [nettoie](#nettoyage) lui-même, et avec prudence.

---

Écrit en Swift, **sans aucune dépendance externe** : AppKit, SwiftUI,
Swift Charts et `du`. 3 488 lignes, un binaire de **1,4 Mo**.

## Installation

### Image disque

Téléchargez le `.dmg` depuis la [dernière
version](https://github.com/UnixSafe/DiskWatch/releases/latest), puis glissez
DiskWatch dans Applications.

<div align="center">
<img src="docs/install.png" alt="Installation par glisser-déposer" width="430">
</div>

**Au premier lancement, macOS bloquera l'application** : elle est signée « ad
hoc », sans certificat Developer ID. Faites un **clic droit sur DiskWatch.app ▸
Ouvrir**, puis **Ouvrir** dans la boîte de dialogue. Une seule fois.

Si le message dit que l'application est « endommagée », c'est l'attribut de mise
en quarantaine :

```bash
xattr -dr com.apple.quarantine /Applications/DiskWatch.app
```

### Depuis les sources

```bash
git clone https://github.com/UnixSafe/DiskWatch.git
cd DiskWatch
./build.sh                 # installe dans ~/Applications
open ~/Applications/DiskWatch.app
```

`./build.sh /Applications` pour installer ailleurs, `./make-dmg.sh` pour
fabriquer l'image disque. Prérequis : macOS 14 ou plus récent, et les outils en
ligne de commande de Xcode pour `swiftc`.

### Linux

Le dossier [`linux/`](linux/) contient un portage en Python 3, sans dépendance :
un service systemd utilisateur et une commande `diskwatch`. Mêmes relevés,
mêmes quatre alertes (via `notify-send`), mêmes règles de nettoyage et mêmes
garde-fous — la liste des fichiers ouverts est lue dans `/proc` plutôt qu'avec
`lsof`.

Sous **GNOME**, une extension ajoute DiskWatch à la barre du haut : une mini-jauge
et l'espace libre, un badge avec le nombre d'agents IA actifs, et un **menu
déroulant graphique** — anneau de capacité, courbe 24 h / 7 j / 30 j avec les
sessions d'agents en bandes, variations, agents regroupés par projet, dossiers,
nettoyage. GNOME charge une nouvelle extension à l'ouverture de session :
déconnectez-vous une fois après l'installation.

<div align="center">
<img src="docs/linux-menu.png" alt="Menu DiskWatch dans la barre du haut de GNOME" width="400">
</div>

Sur les autres bureaux (KDE…), une icône StatusNotifierItem offre un menu texte.

Le bouton « moniteur » du menu, ou `diskwatch panel`, ouvre le **tableau de bord**
en plein écran : espace libre et six indicateurs (tendance, variations 1 h / 24 h /
7 j, agents actifs, dernier nettoyage), grande courbe 6 h à 30 jours avec lecture
au survol et sessions d'agents en bandes, agents actifs, dossiers, historique des
sessions terminées, aperçu et lancement du nettoyage. GTK 4 et libadwaita.

<div align="center">
<img src="docs/linux-panel.png" alt="Tableau de bord DiskWatch sous Linux" width="900">
</div>

```bash
./linux/install.sh          # ~/.local/bin/diskwatch + service diskwatch.service
diskwatch status            # volume, tendance, agents actifs, dossiers
diskwatch agents            # sessions d'agents IA, actives et terminées
diskwatch clean --dry-run   # aperçu du nettoyage
diskwatch scan              # mesure immédiate des dossiers
```

Il ajoute le **suivi des agents IA** : toutes les 30 s, il repère les sessions
de Claude Code, Codex, Gemini CLI, Aider, OpenCode, Cursor Agent, Goose… (liste
`agentSignatures`, modifiable), note leur dossier de travail, mesure ce dossier
au début et à la fin, et l'espace libre du volume pendant la session. Une
session qui a fait grossir son projet, ou consommé le disque, de plus de
`agentGrowthGo` (2 Go par défaut) déclenche une notification ; une chute rapide
nomme les agents en cours. Les dossiers de travail des sessions actives
s'ajoutent à la mesure des dossiers. L'espace consommé est celui du volume
entier : avec plusieurs agents en parallèle, il se partage entre eux.

Réglages dans `~/.config/diskwatch/config.json` (rechargés à chaud), données
dans `~/.local/share/diskwatch/` (`agents.jsonl` en plus des fichiers macOS).
`./linux/install.sh --uninstall` retire le service et la commande.

## Le panneau

<div align="center">
<img src="docs/panel.png" alt="Panneau principal de DiskWatch" width="430">
</div>

Clic gauche sur l'icône de la barre :

- **anneau de capacité** et espace libre, avec le taux d'occupation ;
- **projection de saturation** — « saturation dans 20 j à ce rythme » — affichée
  seulement quand la pente est franchement négative, et jamais au-delà d'un an ;
- **courbe** sur 24 h, 7 jours ou 30 jours, et tendance en Go/h lissée sur 3 h ;
- **variations** à 1 h, 24 h et 7 jours ;
- **dossiers surveillés**, les plus en croissance d'abord puis les plus gros,
  chacun avec sa taille, sa variation et un filet de proportion ;
- **copie du rapport** en texte dans le presse-papiers.

Clic droit : menu contextuel avec réglages, rapport, analyse immédiate, nettoyage immédiat, quitter.

Le même panneau filmé, puis les réglages — cette fois ce sont de vraies captures
d'écran de l'application :

<div align="center">
<img src="docs/demo.gif" alt="Captures de DiskWatch en fonctionnement" width="420">
</div>

La vue 30 jours raconte ce que les 24 heures ne montrent pas — ici une dérive
lente, puis un grand nettoyage :

<div align="center">
<img src="docs/panel-30j.png" alt="Vue sur 30 jours" width="430">
</div>

## Les quatre alertes

| Alerte | Déclenchement | Anti-répétition |
|---|---|---|
| Espace faible | franchissement d'un seuil, 60 / 30 / 15 / 7 Go par défaut | une fois par seuil, réarmé si l'espace remonte de 8 % au-dessus |
| Chute rapide | perte ≥ 5 Go en 1 h | 30 min, et déclenche une mesure des dossiers |
| Baisse continue | perte ≥ 25 Go sur 24 h | 24 h |
| Dossier qui gonfle | un dossier prend ≥ 5 Go entre deux mesures | 6 h par dossier |

La chute rapide enchaîne sur une mesure des dossiers : vous recevez d'abord
« −7 Go en 1 h », puis « Developer/CoreSimulator : +6,8 Go » quelques minutes
plus tard. Le coupable se désigne tout seul.

## Nettoyage

Un agent IA laisse derrière lui des caches de compilation, des dossiers de test
et des index que plus personne ne lira. DiskWatch les retire seul, à la
fréquence choisie (6, 12 ou 24 h), ou tout de suite quand un seuil d'espace faible
est franchi. Cinq règles, activables séparément :

| Règle | Ce qu'elle retire | Par défaut |
|---|---|---|
| Caches de compilation | les fichiers inutilisés de `~/Library/Caches/go-build` et `staticcheck`, un par un | oui |
| Restes temporaires | les entrées de `/private/tmp` et du dossier temporaire dont le nom suit un motif (`*gocache*`, `*.test`, `jest_*`, `eventflow-*`…) | oui |
| Index de code orphelins | les bases `codebase-memory-mcp` dont le projet n'existe plus | oui |
| `node_modules` inactifs | les `node_modules` de projets sans modification depuis 14 à 90 jours | non |
| Runs Playwright anciens | les dossiers `e2e/test-results/runs/eventflow-playwright-*` de chaque worktree des dépôts listés, intacts depuis 3 à 30 jours (7 par défaut) | oui |

Rien n'est supprimé qui soit **ouvert** par un processus (un `lsof` par passage)
ni **modifié depuis moins de 24 h** (réglable, 3 h pour les caches en urgence).
Un index n'est retiré que si le parcours du disque prouve que son projet a
disparu : dans le doute, il reste. Un run Playwright n'est retiré que si Git
confirme qu'il l'ignore et n'y suit aucun fichier ; les worktrees sont ceux que
donne `git worktree list`, et rien d'autre ne part de `e2e/test-results`. La
liste des dépôts est vide par défaut : la règle ne fait rien tant qu'aucun dépôt
n'y est inscrit, dans l'onglet « Nettoyage » ou par la clé `playwrightRunsRepos`
de `config.json`.
L'onglet « Nettoyage » des réglages propose un **aperçu** qui chiffre ce qui
partirait, avec les mêmes garde-fous, sans rien supprimer.

Le même passage se lance depuis le terminal, sans démarrer l'application :

```bash
~/Applications/DiskWatch.app/Contents/MacOS/DiskWatch --clean --dry-run   # aperçu
~/Applications/DiskWatch.app/Contents/MacOS/DiskWatch --clean             # passage réel
```

`--urgent` abaisse l'âge minimal des caches à 3 h et la conservation des runs
Playwright à 3 jours.

## Réglages

Cinq onglets, modifiables à chaud — aucun redémarrage n'est nécessaire.

| | |
|---|---|
| <img src="docs/settings-general.png" alt="Onglet Général" width="330"> | <img src="docs/settings-alertes.png" alt="Onglet Alertes" width="330"> |
| **Général** — format de l'icône, fréquence des relevés et des mesures, conservation de l'historique, lancement à l'ouverture de session. | **Alertes** — notifications, seuils d'espace faible (ajout et retrait libres), sensibilité des trois détections de dérive. |
| <img src="docs/settings-dossiers.png" alt="Onglet Dossiers" width="330"> | <img src="docs/settings-apropos.png" alt="Onglet À propos" width="330"> |
| **Dossiers** — liste des chemins surveillés, avec leur taille mesurée. Ajout par un sélecteur Finder. | **À propos** — compteurs, accès au dossier de données, remise à zéro. |

L'onglet **Nettoyage** (sans capture pour l'instant) regroupe la fréquence, l'âge
minimal, les règles, les listes de caches et de motifs, et l'aperçu.

Évitez d'imbriquer un chemin surveillé dans un autre : les tailles seraient
comptées deux fois et les variations deviendraient illisibles.

## L'icône de la barre

<div align="center">
<img src="docs/menubar.png" alt="Formats d'icône : jauge et icône seule" width="320">
</div>

Quatre formats au choix : **jauge** (34 pt, à gauche ci-dessus), **icône seule**
(38 pt, à droite), **icône + nombre**, **icône + taille**. La jauge donne le taux
d'occupation d'un coup d'œil et reste le format par défaut — pour la raison
expliquée juste en dessous.

## Deux limites, dites franchement

### La barre de menus peut être pleine

Quand elle est saturée, macOS attribue une position au nouvel élément mais **ne
le dessine pas**. Ce n'est pas propre à DiskWatch : le symptôme se reproduit avec
une application témoin de douze lignes.

Mesuré sur la machine de développement, barre bien remplie :

| Format | Largeur | Dessiné ? |
|---|---|---|
| Jauge | 34 pt | oui |
| Icône seule | 38 pt | oui |
| Icône + nombre | 73 pt | **non** |

En « icône + nombre », l'accessibilité rapporte bien une position et une taille,
mais `CGWindowListCopyWindowInfo` ne renvoie aucune fenêtre : l'emplacement est
réservé, rien n'est peint. D'où la jauge par défaut. Si l'icône reste invisible,
il faut libérer de la place dans la barre.

Pour savoir si l'élément est dessiné ou seulement alloué :

```bash
osascript -e 'tell application "System Events" to tell process "DiskWatch" \
  to get {position, size} of menu bar item 1 of menu bar 1'
```

Comparez la position obtenue avec celle de l'élément visible le plus à gauche.

### Les bannières portent l'identité de l'Éditeur de script

L'application est signée « ad hoc ». Sans certificat Developer ID, macOS
n'accorde pas l'autorisation `UNUserNotificationCenter` et le code retombe sur
`osascript`. Les alertes arrivent normalement, seul l'habillage est faux.

Avec un certificat, remplacez `codesign --force --sign -` par votre identité
dans `build.sh` : le code bascule seul sur l'API native, l'autorisation étant
relue à chaque envoi.

## Permissions

La mesure des dossiers lit `~/Documents`, `~/Downloads` et `~/Library`, et la
règle des `node_modules` parcourt `~/Documents`. macOS demande l'autorisation au
premier passage. Pour ne plus être interrompu,
accordez l'**Accès complet au disque** à DiskWatch.app dans Réglages Système ▸
Confidentialité et sécurité. Les dossiers refusés sont simplement absents du
relevé, sans erreur ; pour le nettoyage, un dossier illisible protège ce qui en
dépend au lieu de le désigner comme disparu.

## Données

Tout vit dans `~/Library/Application Support/DiskWatch/`, en clair, et rien ne
sort de la machine :

| Fichier | Contenu |
|---|---|
| `history.jsonl` | un relevé par ligne, purgé selon la durée de conservation (~1 Mo/an) |
| `cleanups.jsonl` | un passage de nettoyage réel par ligne, sans le détail des éléments |
| `folders.json` | les deux dernières mesures, pour calculer les variations |
| `state.json` | mémoire anti-répétition des alertes |
| `config.json` | les réglages |

[`config.example.json`](config.example.json) donne un `config.json` complet, aux
valeurs par défaut. Seule `playwrightRunsRepos` y porte un chemin d'exemple, à
remplacer par vos dépôts ou à vider. Toutes les clés sont facultatives : une clé
absente prend sa valeur par défaut.

## Coût

Le relevé d'espace libre est un appel système, négligeable. Un passage de
nettoyage lit les entrées des caches et des dossiers temporaires en priorité
basse : de une à quelques secondes en régime courant, annulable depuis le panneau. La mesure des
dossiers lance des `du -skx` en `nice -n 10`, six en parallèle, à l'intervalle
choisi : quelques minutes de lecture d'inodes en priorité basse, annulables
depuis le panneau.

## Architecture

```
Sources/
  Support/Formatting.swift   formats français, abréviation des chemins
  Models/Models.swift        relevés, instantanés, réglages, gravité, nettoyage
  Core/Disk.swift            lecture du volume de données
  Core/Store.swift           persistance (JSONL append-only)
  Core/FolderScanner.swift   du parallélisé, annulable
  Core/Cleaner.swift         les cinq règles de nettoyage et leurs garde-fous
  Core/Analyzer.swift        tendances et classement
  Core/Notifier.swift        notifications, avec repli osascript
  Core/LoginItem.swift       SMAppService, avec repli LaunchAgent
  App/AppState.swift         état observable, orchestration, alertes
  App/AppController.swift    élément de barre, panneau, fenêtre de réglages
  App/CleanupCLI.swift       DiskWatch --clean, rapport texte
  UI/Theme.swift             couleurs et métriques
  UI/StatusIcon.swift        rendu de l'icône de barre
  UI/PanelView.swift         panneau principal
  UI/SettingsView.swift      réglages

Resources/
  make-icon.swift            dessine l'icône de l'application
  make-icns.sh               assemble le .icns dans toutes les tailles
  make-motion.swift          rend les 120 images de l'illustration animée

build.sh                     compile, fabrique le bundle, signe
make-dmg.sh                  fabrique l'image disque de distribution
```

Les captures de ce README utilisent un jeu de données de démonstration : les
chemins affichés sont des dossiers système génériques, pas ceux d'un poste réel.

## Licence

MIT — voir [LICENSE](LICENSE).
Journal des modifications : [CHANGELOG.md](CHANGELOG.md).
