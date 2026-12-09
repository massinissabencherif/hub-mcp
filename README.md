# hub-mcp

Donne à **chaque session Claude Code** l'état de mes projets, et lui permet de le mettre à jour proprement.

Mes projets sont suivis dans un dépôt « hub » (privé) : une fiche Markdown par projet (objectif, étapes, statut,
prochaine étape, blocages, journal), une feuille de route et un journal des décisions. hub-mcp en est l'interface
pour Claude :

- **Au démarrage** d'une session dans un dossier du labo, un hook `SessionStart` injecte un résumé de l'état des
  projets (40 lignes maximum, ~40 ms).
- **Pendant la session**, un serveur MCP (stdio) expose 10 outils :

  | Lecture | Écriture (un commit git par écriture) |
  | --- | --- |
  | `projets`, `projet`, `roadmap`, `decisions` | `noter`, `prochaine_etape`, `ajouter_blocage`, `lever_blocage`, `cocher_etape`, `decider` |

- **Skills servis par MCP** : le même serveur sert des dossiers de skills (par défaut le skill `equipe-ia` de
  labo-moniteur) via l'extension officielle `io.modelcontextprotocol/skills` (`skills/list`, `skills/get`,
  `resources/read` sur `skill://<nom>/<fichier>`). Claude Code ≥ 2.1.331 les affiche sous `/hub:<nom>`, dans le
  terminal ; pas encore en mode `claude -p` ni dans l'extension VS Code. Un fichier ajouté ou modifié est servi sans
  redémarrer le serveur.

## Garanties

- **Écritures chirurgicales** : seule la section visée change, le reste de la fiche est conservé octet pour octet
  (fins de ligne comprises) ; une section absente est créée à sa place ; les blocs de code et les titres sont respectés.
- **Structure protégée** : aucun texte reçu ne peut créer un titre ni un bloc de code ; un blocage levé est rayé et
  daté, jamais effacé.
- **Sûreté** : écritures limitées aux fiches et au journal des décisions du hub, liens symboliques refusés ; tout
  texte contenant un secret (clé d'API, jeton, mot de passe) est refusé, rien n'est commité.
- **Git** : tout le cycle lecture → écriture → commit sous verrou ; un commit ne contient que le fichier modifié ;
  refus si ce fichier a des modifications non commitées ; écritures simultanées sans perte (testé à 10 en parallèle).
- **Skills en lecture seule et bornés** : seuls les fichiers ordinaires listés par le catalogue sont lus (ni liens
  symboliques, ni fichiers cachés, ni chemin construit depuis l'URI) ; 512 fichiers et 16 Mio maximum, taille
  contrôlée avant lecture ; un skill invalide est ignoré sans empêcher le serveur de démarrer.
- **Le hook ne gêne jamais une session** : code de sortie 0, aucune sortie hors des dossiers du labo, n'importe pas le
  SDK MCP.

## Installation

```bash
uv sync
claude mcp add --scope user hub -e PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m hub_mcp.serveur
```

Hook `SessionStart` dans `~/.claude/settings.json` :

```json
{"type": "command", "command": "PYTHONPATH=<chemin>/hub-mcp <chemin>/hub-mcp/.venv/bin/python -m hub_mcp.resume", "timeout": 5}
```

Configuration partagée avec [labo-moniteur](https://github.com/massinissabencherif/labo-moniteur) :
`~/.labo-ia/config.toml` (`hub`, `racines`, et `skills` : liste des dossiers de skills à servir).

## Tests

```bash
.venv/bin/python -m pytest -q
```

Le hub d'exemple (`tests/fixtures/hub-exemple/`) reproduit la structure des fiches réelles avec un contenu fictif.

Construit avec l'équipe IA de [labo-moniteur](https://github.com/massinissabencherif/labo-moniteur) : conception par
Claude relue par Antigravity, code par Codex, relecture par Antigravity (2 points bloquants trouvés et corrigés),
vérification et intégration par Claude.
