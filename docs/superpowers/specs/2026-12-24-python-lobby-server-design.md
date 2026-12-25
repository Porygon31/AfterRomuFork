# Serveur d'accueil en Python : conception

Taille : petite. Un script, un test, une section dans le README.

> Depuis, le serveur affiche aussi un site web, et les comptes se créent dessus :
> voir `2026-12-25-website-design.md`.

## But

Rejouer à AfterRomu entre amis, chacun chez soi, avec un VPN. Le site d'origine
(`romu.soft.free.fr`) est mort : la page que le jeu appelle répond 404. Le script
le remplace pour que le menu en ligne remarche : comptes, liste des parties,
scores et chat.

## Ce que le script ne fait pas

- **Il n'héberge pas les matchs.** Ils passent directement entre les PC
  (DirectPlay) ; un joueur est l'hôte.
- **Il ne gère pas le VPN.** On installe Tailscale à part.
- **Il n'envoie ni maps ni musiques.** Le jeu reçoit les maps sous forme de
  `.exe` qu'il lance sans vérifier.
- Pas de tournois (bouton caché dans le jeu), de comptes administrateurs ni
  d'e-mail.
- Aucun changement dans le code C++.

À éviter à tout prix : un serveur visible depuis Internet, ou une réponse trop
longue qui plante le jeu.

## Approches étudiées

| Approche | Pour | Contre |
|---|---|---|
| 1. VPN + mode réseau local | Rien à coder | Ni comptes, ni liste, ni scores, ni chat hors match |
| **2. VPN + nouveau script Python (choisie)** | Le menu en ligne remarche sans recompiler | Un PC doit rester allumé |
| 3. VPN + ComuStrike_Server | Existe déjà | Pas lu, compatibilité avec la v140 inconnue |

La 2 a été choisie parce qu'elle rend tout le menu en ligne. La 1 sert de test
préalable : les matchs passent par le même chemin.

## Utilisation

```
python3 server/romu_server.py 100.64.0.5    (Linux)
py server\romu_server.py 100.64.0.5         (Windows)
```

- Le script tourne sous Linux et Windows, avec Python 3.9 ou plus récent.
- L'argument est l'adresse VPN du PC qui fait tourner le script. Il n'écoute que
  sur elle : rien n'est exposé à Internet. Une partie ne peut pas non plus être
  annoncée en `127.0.0.1`, une adresse que les autres ne pourraient pas joindre.
- Ports TCP : **8080** pour le site (pas besoin de root) et **2001** pour le chat
  (fixé dans le jeu).
- `server/maps.txt` contient les maps que tout le monde possède, une par ligne.
  `.wad` en fin de ligne est accepté, pour pouvoir coller une liste de fichiers.
  L'UTF-16 que PowerShell écrit par défaut est accepté aussi.
- Chaque joueur met `100.64.0.5:8080` sous `[server_xml]` dans `data/config.ini`.
  L'adresse du chat est envoyée par le script à la connexion.

## Fonctionnement

Un seul fichier, bibliothèque standard uniquement, un seul thread (`asyncio`) :
aucun accès simultané aux données. Comptes et scores sont dans une base SQLite,
`server/romu.db`. Les parties en cours restent en mémoire.

### Site (port 8080)

Le jeu appelle `GET /script/romustrike/xml_layer.php?crypt=1<hexa>`. L'hexa est un
XOR avec une clé de 4 octets répétée (`01 00 00 00` dans ce dépôt). Toute requête
commence par `method=`, donc le script retrouve la clé tout seul. Une fois décodé :
`method=...&CLE=valeur&...&LAVERSION=140`.

| Méthode | Réponse |
|---|---|
| `get_id` | `ID_PLAYER`. Pseudo inconnu ou mauvais mot de passe : `0` |
| `info_joueur` | `NAME`, `ERROR` (0 ou 1), `VALIDE`=1, `IS_OP`=0, `SCORE`, `SCROLL`, `PANEL`, `STATS` (10 meilleurs scores), `ROMUCHAT` (adresse du script) |
| `get_mp3` | un seul élément : `NAME`=`vito_1`, `ID`=1 |
| `get_map` | pour chaque map : `NAME`, `WADMD5` et `BSPMD5` vides |
| `set_server` | enregistre la partie avec l'adresse IP de l'appelant ; renvoie son numéro, `0` en cas d'échec |
| `get_server` | pour chaque partie : attributs `IP`, `SERVERID`, `PLAYERID` ; `NOM`, `VERSION`, `COMMENT`, `MD5`, `DESC`, `MAP` |
| `joinserver` | le numéro de la partie |
| `delete_server` | retire la partie, seulement si l'appelant en est l'hôte |
| `score_plus`, `quitter_server` | enregistre `LESCORE` |
| tout le reste, ou une requête invalide | `<root/>` |

- Toutes les méthodes sauf `get_id` vérifient `LENUM` et `LEPASS`.
- La réponse est toujours du XML valide : sinon le jeu affiche « erreur accés xml ».
- Réponses en ASCII, accents écrits `&#233;`, pour éviter tout problème d'encodage.
- En-tête `Cache-Control: no-store` : sans lui, Windows peut resservir une vieille
  liste de parties.

### Chat (port 2001)

Messages XML terminés par un octet nul. Le script lit `<pseudo>` et `<msg>`, puis
renvoie le message à tout le monde, expéditeur compris, car le jeu n'affiche pas
lui-même ce qu'on envoie. Les messages `<who>`, envoyés toutes les 20 s, servent
seulement à savoir que le joueur est là.

### Modération

Les commandes se tapent dans la fenêtre du serveur, pas dans le chat du jeu : le
chat croit n'importe quel pseudo.

| Commande | Message envoyé | À qui |
|---|---|---|
| `kick PSEUDO` | `<KILL />` | ce joueur, sauf s'il est l'hôte : le jeu ne le ferait pas sortir |
| `night on` / `off` | `<NIGHT>1</NIGHT>` / `0` | les joueurs en match seulement |
| `storm on` / `off` | `<STORM>0</STORM>` / `1` (inversé dans le jeu) | tous |
| `scroll TEXTE` | `<SCROLL><LINE>…</LINE></SCROLL>`, 150 caractères au plus | tous |
| `say TEXTE` | message de chat signé `SERVEUR` | tous |

Hors d'un match, `<NIGHT>` fait lire au jeu une liste de joueurs vide et peut le
faire planter. Un joueur est « en match » après `joinserver` ou un `<who>` qui
contient `<id_player>`. Il ne l'est plus après `quitter_server`, un `<who>` sans
`<id_player>` ou une déconnexion. Reste un risque de 20 s au plus si l'hôte
disparaît d'un coup, le temps du `<who>` suivant.

### Parties abandonnées

Une partie disparaît quand l'hôte la ferme, quand il en crée une autre, ou quand
son chat se coupe. Le chat est coupé après 90 s de silence.

## Sécurité

- Mots de passe hachés avec `scrypt` et un sel, jamais écrits dans les logs.
- Le jeu les envoie presque en clair : c'est le VPN qui chiffre le trajet.
- Pseudo : 1 à 15 caractères parmi lettres sans accent, chiffres et `_ . -`.
- L'adresse MAC envoyée par le jeu est ignorée.
- `romu.db` et `maps.txt` ne sont pas suivis par Git.

Le jeu copie les réponses sans vérifier leur taille. Le script coupe donc tout :

| Champ | Maximum envoyé | Place dans le jeu |
|---|---|---|
| nom de map | 40, et 100 maps au plus | 50 |
| `COMMENT` | 60 | 100 |
| `DESC` | 100 | 500, puis 200 à l'affichage |
| `PANEL`, `STATS` | 400 | 1000, puis 500 à l'affichage |
| `SCROLL` | 400 | 600, dont 98 déjà pris |
| message de chat | 200 | 65 535 (60 caractères affichés) |

## Limites connues

- **Musique obligatoire :** chaque joueur doit avoir `data/mp3/vito_1.mp3`. Sinon
  le jeu tente de la télécharger dès la connexion et peut planter. N'importe quel
  MP3 renommé ainsi convient.
- **Maps identiques chez tous**, pour la même raison.
- **Pas d'accents** dans le pseudo, le mot de passe ou la description d'une
  partie : le jeu les encode mal.
- **Après un redémarrage du script, il faut relancer le jeu** : il ne se
  reconnecte jamais au chat de lui-même, et sans chat une partie abandonnée reste
  dans la liste.
- Le chat fait confiance au pseudo envoyé : un ami peut se faire passer pour un
  autre.

## Tests

`server/test_romu_server.py` (`unittest`) lance le script sur `127.0.0.1` avec une
base temporaire et joue le rôle du jeu :

1. connexion, reconnexion, pseudo inconnu ou mauvais mot de passe refusé ;
2. partie créée, visible par un autre joueur, puis retirée dans les trois cas ;
3. un joueur ne peut pas retirer la partie d'un autre ;
4. score conservé après redémarrage du script ;
5. message de chat reçu par tous, y compris avec `<` et `&` ;
6. requêtes invalides et champs trop longs : réponse valide et coupée ;
7. chaque commande de modération : bon message, aux bons joueurs seulement.

Le vrai jeu ne peut pas être lancé dans cet environnement. À vérifier à la main,
dans l'ordre : le mode réseau local à travers le VPN, puis le menu en ligne.

## Laissé au développeur

L'organisation interne du script, le texte d'accueil et le format des logs.
