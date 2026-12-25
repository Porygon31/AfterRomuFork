# Site web RomuStrike : conception

Taille : petite. Quatre pages ajoutées au serveur d'accueil, sans rien à installer.

## But

Retrouver entre amis l'ambiance de l'époque : passer sur le site, voir qui joue,
regarder le classement, puis lancer une partie. Le site d'origine n'existe plus.

L'écran de connexion du jeu dit déjà « allez vous inscrire sur » suivi de
l'adresse du serveur. Aujourd'hui cette adresse ne mène à aucune page.

## Ce que le site ne fait pas

- Pas de forum ni de wiki : ils étaient déjà hébergés à part en 2008.
- Pas de tournois pour l'instant.
- Pas de connexion au site, de profil, ni d'administration : les news s'écrivent
  dans un fichier.
- Pas de téléchargement du jeu ou des maps.
- Aucun changement dans le code C++.

À éviter à tout prix : un site visible depuis Internet, ou une page qui empêche
le jeu de se connecter.

## Approches étudiées

| Approche | Pour | Contre |
|---|---|---|
| 1. Dans le serveur actuel | Un script, une adresse, parties en cours déjà connues | Relancer le serveur pour changer une page |
| 2. Un deuxième script, base commune | Le site se modifie sans couper le jeu | Deux programmes, deux adresses, parties à écrire dans la base |
| 3. PHP et MySQL | Le plus authentique | Tout à installer, mêmes défauts que la 2 |
| **Mélange des trois (choisi)** | Voir ci-dessous | Changer le code Python demande toujours de relancer |

Le mélange choisi :

- de la 1, le serveur actuel répond pour le jeu et pour le site ;
- de la 2, les pages sont des fichiers à part, relus à chaque visite ;
- de la 3, l'ambiance seulement : adresses en `.php`, tableaux, pas de
  JavaScript. C'est Python qui répond.

## Les pages

| Adresse | Page |
|---|---|
| `/` et `/index.php` | Accueil |
| `/serveurs.php` | Parties en cours |
| `/classement.php` | Classement |
| `/inscription.php` | Création de compte |
| `/style.css` | Le look |

Ce qui suit le `?` est ignoré : `index.php?lang=FR&selmenu=1`, une adresse de
2005, ouvre l'accueil. Toute autre adresse répond exactement comme aujourd'hui,
pour ne rien changer au jeu.

```
ROMUSTRIKE       Accueil | Serveurs | Classement | Inscription

ACCUEIL
25/12/2026 - Le site est de retour !
En ligne : VIPER (en match), Bob (au menu)

SERVEURS EN LIGNE
Joueur   Ouvert le             Version   Map        Infos
VIPER    2026-12-25 20:42:56   140       sniper_2   SNIPER 8j mdp

CLASSEMENT DES JOUEURS
#   Joueur   Kills   Morts   Ratio
1   VIPER    120     40      3.00
2   Bob      15      0       -

INSCRIPTION
Pseudo        [               ]   15 caractères
Mot de passe  [          ]        10 caractères, en majuscules
              [ S'inscrire ]
```

### Accueil

Les news sont du texte écrit à la main dans le fichier de la page. « En ligne »
liste les joueurs connectés au chat du jeu, en match ou au menu.

### Serveurs

Une ligne par partie. « Infos » donne le mode, le nombre de places et `mdp` si la
partie est privée. Le serveur ne sait pas combien de joueurs sont dedans.

### Classement

- Trié par kills, puis par morts (le moins d'abord), puis par pseudo. 100 lignes
  au plus. Un compte sans kill ni mort n'apparaît pas.
- **Kills** : le score déjà enregistré, car le jeu y ajoute 1 par kill.
- **Morts** : nouveau. Le jeu envoie un `score_plus` avec `KILLED` chaque fois que
  le joueur est tué par un autre ; chacun ajoute 1. Se suicider avec la touche S
  ou sauter sur sa propre grenade ne compte pas : le jeu ne le signale pas.
- **Ratio** : kills ÷ morts, deux décimales, `-` sans mort.
- Les morts d'avant la mise à jour n'existent nulle part : le ratio des anciens
  comptes sera donc trop flatteur au début.

### Inscription

Le jeu impose ses limites, sinon le compte ne marcherait pas en match :

- **Son clavier n'écrit que** `A` à `Z` en majuscules, les chiffres et `. _ - @`.
- **Mot de passe** : 1 à 10 caractères parmi ceux-là. Le site le met lui-même en
  majuscules. L'espace est refusé, car le jeu le perd en relisant son fichier.
- **Pseudo** : même règle qu'aujourd'hui, 1 à 15 lettres, chiffres ou `_ . -`. Les
  majuscules n'y comptent pas.

- **Le mot de passe s'affiche en clair** pendant la saisie : le joueur doit voir
  ce qu'il devra retaper dans le jeu, et il n'y a pas de « mot de passe oublié ».

Messages : compte créé, pseudo déjà pris, pseudo refusé, mot de passe refusé. La
page conseille de ne pas réutiliser un vrai mot de passe.

**On ne s'inscrit plus que sur le site.** Aujourd'hui, un pseudo inconnu tapé dans
le jeu crée un compte, donc une faute de frappe aussi. Le jeu affichera à la place
« COMPTE JOUEUR INCONNU », un message prévu à l'époque. Les comptes existants
continuent de marcher.

## Fonctionnement

```
server/romu_server.py         le serveur, avec le code du site
server/site/page.html         cadre commun : bandeau, menu, bas de page
server/site/accueil.html      les news
server/site/serveurs.html
server/site/classement.html
server/site/inscription.html
server/site/style.css
```

- Bibliothèque standard uniquement, Linux et Windows, Python 3.9 ou plus récent.
- Les pages contiennent des repères comme `$joueurs`, remplacés par
  `string.Template`. Un `$` de trop dans une news ne casse pas la page.
- Si un fichier manque, le visiteur voit une erreur, la fenêtre du serveur dit
  lequel, et le jeu continue.
- La base garde le même fichier et gagne une colonne `deaths`, ajoutée au
  démarrage si elle manque. Aucun compte ni score n'est perdu.
- L'heure d'ouverture d'une partie est celle du PC qui héberge.

## Sécurité

- Le site n'écoute que sur l'adresse VPN, comme le reste du serveur.
- Tout ce qui vient d'un joueur (pseudo, map, infos) est échappé avant
  d'entrer dans une page.
- Une visite ne peut ouvrir que les fichiers de la liste ci-dessus.
- Formulaire limité à 2000 octets et 10 secondes.
- Mots de passe hachés comme aujourd'hui, jamais écrits dans les logs.

## Tests

Ajoutés à `server/test_romu_server.py`, écrits avant le code :

1. un compte créé sur le site se connecte dans le jeu, même tapé en minuscules ;
2. pseudo pris, pseudo ou mot de passe refusé : message clair, aucun compte créé ;
3. un pseudo inconnu dans le jeu est refusé et ne crée rien ;
4. une partie ouverte apparaît sur la page, puis disparaît ;
5. une map nommée `<script>` s'affiche comme du texte ;
6. kills, morts, ratio et ordre du classement ;
7. une base sans la colonne `deaths` garde ses comptes et ses scores ;
8. une page modifiée change sans relancer le serveur ; une page absente ne gêne
   pas le jeu ;
9. les adresses du jeu répondent comme avant.

Les pages seront aussi ouvertes dans un vrai navigateur. Le vrai jeu ne peut pas
être lancé dans cet environnement.

## À mettre à jour en même temps

- `README.md` : inscription sur le site, écrire une news, mots de passe.
- `2026-12-24-python-lobby-server-design.md` : il dit « ni de site web » et décrit
  la création de compte depuis le jeu.

## Laissé au développeur

L'organisation du code et le look. Aucune capture du site d'origine n'a pu être
consultée : le style sera celui d'un site de 2005 (fond sombre, petite police,
largeur fixe), pas une copie. Il se change dans `style.css`.
