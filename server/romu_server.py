#!/usr/bin/env python3
"""Serveur d'accueil pour AfterRomu : site web, comptes, liste des parties, scores et chat.

Il remplace le site romu.soft.free.fr, qui n'existe plus. Les matchs passent
directement entre les joueurs, pas par ce script. Voir le README.
"""

import argparse
import asyncio
import codecs
import functools
import hashlib
import html
import ipaddress
import itertools
import logging
import os
import re
import secrets
import sqlite3
import string
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

HTTP_PORT = 8080
CHAT_PORT = 2001  # fixe dans le jeu (src/engine.cpp)
CHAT_TIMEOUT = 90  # secondes ; le jeu se manifeste toutes les 20 s
MAX_MAPS = 100  # taille de maplist_t dans le jeu
MAX_GAMES = 100
MAX_MAP_NAME = 40
MAX_FORM = 2000  # octets
MUSIC = "vito_1"  # sans musique proposee, le jeu lit une memoire non initialisee
MODES = {"1": "CTF", "2": "TEAM", "4": "SNIPER"}
SITE = Path(__file__).resolve().parent / "site"
PAGES = {  # adresse -> fichier de SITE ; toute autre adresse est pour le jeu
    "/": "accueil.html",
    "/index.php": "accueil.html",
    "/serveurs.php": "serveurs.html",
    "/classement.php": "classement.html",
    "/inscription.php": "inscription.html",
    "/style.css": "style.css",
}
NAME = re.compile(r"[A-Za-z0-9_.-]{1,15}")
PASSWORD = re.compile(r"[A-Z0-9._@-]{1,10}")  # ce que le jeu sait taper (Engine::input_text_key)
# pas de vrai XML : le jeu n'echappe ni < ni & dans ce que tape le joueur
MESSAGE = re.compile(r"<pseudo>(.*?)</pseudo><msg>(.*)</msg>", re.DOTALL)
HELP = "Commandes : kick PSEUDO | night on/off | storm on/off | scroll TEXTE | say TEXTE"

log = logging.getLogger("romu")


def decrypt(crypt):
    """Inverse de CXmlMessaging::Crypt : un '1', puis de l'hexa XOR une cle de 4 octets."""
    data = bytes.fromhex(crypt[1:])
    key = bytes(a ^ b for a, b in zip(data, b"meth"))  # toute requete commence par "method="
    text = bytes(byte ^ key[i % 4] for i, byte in enumerate(data)).decode("cp1252", "replace")
    return dict(part.partition("=")[::2] for part in text.split("&"))


def read_text(path):
    """PowerShell ecrit en UTF-16, le Bloc-notes en UTF-8 avec ou sans BOM, ou en ANSI."""
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def read_maps(path):
    lines = read_text(path).splitlines()
    names = [re.sub(r"\.wad$", "", line.strip(), flags=re.IGNORECASE) for line in lines]
    return [name for name in names if 0 < len(name) <= MAX_MAP_NAME][:MAX_MAPS]


def clean(text, limit):
    """Le jeu copie les textes sans verifier leur taille : tout ce qu'on lui renvoie passe par ici."""
    return "".join(char for char in text if char.isprintable())[:limit]


def add(parent, tag, text, limit=100):
    ET.SubElement(parent, tag).text = clean(str(text), limit)


def fill(name, values):
    """Remplace les $reperes d'un fichier du site. Un $ inconnu reste tel quel."""
    return string.Template(read_text(SITE / name)).safe_substitute(values)


def rows(lines, empty):
    """Lignes d'un tableau HTML, ou le texte `empty` s'il n'y en a pas."""
    cells = ["".join(f"<td>{html.escape(str(cell))}</td>" for cell in line) for line in lines]
    return "\n".join(f"<tr>{line}</tr>" for line in cells or [f'<td colspan="9">{empty}</td>'])


@functools.lru_cache(maxsize=256)  # le jeu renvoie le mot de passe a chaque requete
def hash_password(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


class Lobby:
    def __init__(self, address, maps, db_path):
        self.address = address
        self.maps = maps
        self.games = {}  # numero de l'hote -> partie : un joueur n'en heberge qu'une
        self.game_ids = itertools.count(1)
        self.chats = {}  # connexion -> adresse IP
        self.names = {}  # adresse IP -> pseudo
        self.playing = set()  # adresses IP des joueurs en plein match
        self.db = sqlite3.connect(db_path)
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS players (id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE,"
            " salt BLOB, hash BLOB, score INTEGER DEFAULT 0)"
        )
        # colonne arrivee avec le site : les bases plus anciennes ne l'ont pas
        if "deaths" not in [column["name"] for column in self.db.execute("PRAGMA table_info(players)")]:
            self.db.execute("ALTER TABLE players ADD COLUMN deaths INTEGER DEFAULT 0")

    async def serve(self, http_port=HTTP_PORT, chat_port=CHAT_PORT):
        return (
            await asyncio.start_server(self.http, self.address, http_port),
            await asyncio.start_server(self.chat, self.address, chat_port),
        )

    # --- comptes

    def find_player(self, column, value, password):
        row = self.db.execute(f"SELECT * FROM players WHERE {column} = ?", (value,)).fetchone()
        if row and secrets.compare_digest(hash_password(password, row["salt"]), row["hash"]):
            return row
        return None

    def login(self, name, password):
        """Renvoie le numero du joueur, ou 0. Le compte se cree sur le site."""
        player = self.find_player("name", name, password)
        return player["id"] if player else 0

    def sign_up(self, form):
        """Cree le compte demande par le formulaire et renvoie le message a afficher."""
        name = form.get("pseudo", "").strip()
        password = form.get("passe", "").upper()  # le jeu ne tape que des majuscules
        if not NAME.fullmatch(name):
            return "Pseudo refusé : 1 à 15 lettres sans accent, chiffres, ou _ . -"
        if not PASSWORD.fullmatch(password):
            return "Mot de passe refusé : 1 à 10 lettres sans accent, chiffres, ou . _ - @"
        if self.db.execute("SELECT 1 FROM players WHERE name = ?", (name,)).fetchone():
            return f"Le pseudo {name} est déjà pris."
        salt = os.urandom(16)
        with self.db:
            self.db.execute(
                "INSERT INTO players (name, salt, hash) VALUES (?, ?, ?)", (name, salt, hash_password(password, salt))
            )
        log.info("Compte cree : %s", name)
        return f"Compte {name} créé. Dans le jeu, connecte-toi avec le mot de passe {password}"

    def save_score(self, player, score):
        if score.isascii() and score.isdigit() and int(score) < 2**31:
            with self.db:
                self.db.execute("UPDATE players SET score = ? WHERE id = ?", (int(score), player["id"]))

    # --- site

    def site(self, path, form):
        """Les fichiers sont relus a chaque visite : on les modifie sans relancer le serveur."""
        name = PAGES[path]
        try:
            if name.endswith(".css"):
                return "200 OK", "text/css; charset=utf-8", read_text(SITE / name).encode()
            message = ""
            if form is not None and name == "inscription.html":
                message = f'<p class="message">{html.escape(self.sign_up(form))}</p>'
            values = {
                "message": message,
                "joueurs": self.online(),
                "parties": rows(map(self.game_line, self.games.values()), "Aucune partie en cours."),
                "classement": rows(self.ranking(), "Aucun score pour l'instant."),
            }
            page = fill("page.html", {"contenu": fill(name, values)})
            return "200 OK", "text/html; charset=utf-8", page.encode()
        except OSError as error:
            log.error("Page du site illisible : %s", error)
            return "500 Internal Server Error", "text/html; charset=utf-8", b"Page indisponible"

    def online(self):
        players = {self.names[ip]: ip in self.playing for ip in self.chats.values() if ip in self.names}
        texts = [f"{name} ({'en match' if playing else 'au menu'})" for name, playing in sorted(players.items())]
        return html.escape(", ".join(texts)) or "personne"

    def game_line(self, game):
        texts = game["texts"]
        return texts["NOM"], game["opened"], texts["VERSION"], texts["MAP"], game["infos"]

    def ranking(self):
        """Le jeu ajoute 1 au score a chaque kill : les deux sont le meme nombre."""
        best = self.db.execute(
            "SELECT name, score, deaths FROM players WHERE score > 0 OR deaths > 0"
            " ORDER BY score DESC, deaths, name LIMIT 100"
        )
        for rank, (name, kills, deaths) in enumerate(best, 1):
            yield rank, name, kills, deaths, f"{kills / deaths:.2f}" if deaths else "-"

    # --- requetes du jeu

    def reply(self, params, ip):
        root = ET.Element("root")
        method = params.get("method")
        password = params.get("LEPASS", "")
        if method == "get_id":
            add(root, "ID_PLAYER", self.login(params.get("LELOGIN", ""), password))
            return root

        player = self.find_player("id", params.get("LENUM"), password)
        if not player:
            if method == "info_joueur":
                add(root, "ERROR", 1)
            elif method in ("set_server", "joinserver"):
                root.text = "0"
        elif method == "info_joueur":
            self.names[ip] = player["name"]
            self.player_info(root, player)
        elif method == "get_mp3":
            music = ET.SubElement(root, "MP3")
            add(music, "NAME", MUSIC)
            add(music, "ID", 1)
        elif method == "get_map":
            for name in self.maps:
                node = ET.SubElement(root, "MAP")
                add(node, "NAME", name)
                add(node, "WADMD5", "")  # vide : le jeu ne compare pas
                add(node, "BSPMD5", "")
        elif method == "set_server":
            root.text = str(self.open_game(player, params, ip))
        elif method == "get_server":
            for host, game in list(self.games.items())[:MAX_GAMES]:
                attributes = {"IP": game["ip"], "SERVERID": str(game["id"]), "PLAYERID": str(host)}
                node = ET.SubElement(root, "SERVER", attributes)
                for tag, text in game["texts"].items():
                    add(node, tag, text)
        elif method == "joinserver":
            self.playing.add(ip)
            root.text = clean(params.get("SERVERID", "0"), 10)
        elif method == "delete_server":
            if str(self.games.get(player["id"], {}).get("id")) == params.get("CLE_SERVEUR"):
                self.close_game(player["id"])
        elif method in ("score_plus", "quitter_server"):
            self.save_score(player, params.get("LESCORE", ""))
            if method == "quitter_server":
                self.playing.discard(ip)
            elif "KILLED" in params:  # envoye une fois par mort causee par un autre joueur
                with self.db:
                    self.db.execute("UPDATE players SET deaths = deaths + 1 WHERE id = ?", (player["id"],))
        return root

    def player_info(self, root, player):
        best = self.db.execute("SELECT name, score FROM players ORDER BY score DESC, name LIMIT 10")
        add(root, "NAME", player["name"])
        add(root, "ERROR", 0)
        add(root, "VALIDE", 1)
        add(root, "IS_OP", 0)
        add(root, "SCORE", player["score"])
        # '*' = retour a la ligne dans le jeu
        add(root, "PANEL", f"Bienvenue {player['name']}*Parties en cours : {len(self.games)}", 400)
        add(root, "STATS", "*".join(["MEILLEURS SCORES"] + [f"{row['name']} {row['score']}" for row in best]), 400)
        add(root, "SCROLL", "Bienvenue sur AfterRomu. Bon match !", 400)
        add(root, "ROMUCHAT", self.address)
        log.info("Connexion : %s", player["name"])

    def open_game(self, player, params, ip):
        self.close_game(player["id"])
        game_map = clean(params.get("LECOMMENT", ""), MAX_MAP_NAME)
        locked = "mdp" if params.get("PRIVEE") == "1" else ""
        details = (MODES.get(params.get("CFT"), ""), params.get("MAX_PLAYERS", "")[:3] + "j", locked)
        infos = " ".join(filter(None, details))
        game = {
            "id": next(self.game_ids),
            "ip": ip,
            "opened": time.strftime("%Y-%m-%d %H:%M:%S"),
            "infos": infos,
            "texts": {
                "NOM": player["name"],
                "VERSION": "140",
                "COMMENT": clean(f"{game_map} {infos}", 60),
                "MD5": params.get("MD5", ""),
                "DESC": params.get("DESC", ""),
                "MAP": game_map,
            },
        }
        self.games[player["id"]] = game
        log.info("Partie ouverte : %s sur %s (%s)", player["name"], game_map, ip)
        return game["id"]

    def close_game(self, host):
        game = self.games.pop(host, None)
        if game:
            log.info("Partie fermee : %s", game["texts"]["NOM"])

    async def http(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            url = (head.split(b" ", 2) + [b""])[1].decode("ascii", "replace")
            path = url.partition("?")[0]
            if path in PAGES:
                form = await self.read_form(head, reader) if head.startswith(b"POST ") else None
                status, kind, body = self.site(path, form)
            else:
                try:
                    params = decrypt(url.partition("?crypt=")[2])
                except ValueError:
                    params = {}
                # ASCII : les accents deviennent &#233;, lisibles quel que soit l'encodage suppose par Windows
                body = ET.tostring(self.reply(params, writer.get_extra_info("peername")[0]))
                status, kind = "200 OK", "text/xml"
            headers = (
                f"HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nCache-Control: no-store\r\nConnection: close\r\n"
                f"Content-Length: {len(body)}\r\n\r\n"
            )
            writer.write(headers.encode("ascii") + body)
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            pass  # client parti ou requete absurde
        finally:
            writer.close()

    async def read_form(self, head, reader):
        size = re.search(rb"\r\nContent-Length: *(\d{1,9})\r\n", head, re.IGNORECASE)
        body = await asyncio.wait_for(reader.readexactly(min(int(size[1]), MAX_FORM) if size else 0), 10)
        return dict(urllib.parse.parse_qsl(body.decode("ascii", "replace")))

    # --- chat

    async def chat(self, reader, writer):
        ip = writer.get_extra_info("peername")[0]
        self.chats[writer] = ip
        try:
            while True:
                data = await asyncio.wait_for(reader.readuntil(b"\0"), CHAT_TIMEOUT)
                self.receive(data.decode("cp1252", "replace"), ip)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            pass  # joueur parti, muet ou message sans fin
        finally:
            del self.chats[writer]
            writer.close()
            if ip not in self.chats.values():
                self.playing.discard(ip)
                for host in [host for host, game in self.games.items() if game["ip"] == ip]:
                    self.close_game(host)

    def receive(self, text, ip):
        found = MESSAGE.search(text)
        if found:  # l'expediteur le recoit aussi : son jeu n'affiche pas ce qu'il envoie
            self.say(found[1], found[2])
        elif "<id_player>" in text:  # <who> : le jeu ne donne ce numero que pendant un match
            self.playing.add(ip)
        else:
            self.playing.discard(ip)

    def say(self, name, text):
        root = ET.Element("racine")
        add(root, "pseudo", name, 15)
        add(root, "msg", text, 200)
        return self.send(root, self.chats)

    def send(self, root, writers):
        for writer in writers:
            writer.write(ET.tostring(root) + b"\0")
        return f"Envoye a {len(writers)} joueur(s)"

    # --- moderation

    def command(self, line):
        """Execute une commande tapee dans la fenetre du serveur et renvoie la reponse a afficher."""
        word, _, text = line.strip().lstrip("/").partition(" ")
        word, text = word.lower(), text.strip()
        root = ET.Element(word.upper())
        if word == "say" and text:
            return self.say("SERVEUR", text)
        if word == "scroll" and text:
            add(root, "LINE", text, 150)
            return self.send(root, self.chats)
        if word == "storm" and text.lower() in ("on", "off"):
            root.text = "0" if text.lower() == "on" else "1"  # inverse dans le jeu
            return self.send(root, self.chats)
        if word == "night" and text.lower() in ("on", "off"):
            root.text = "1" if text.lower() == "on" else "0"
            # hors d'un match, ce message ferait planter le jeu (Engine::xmlsocket)
            return self.send(root, [writer for writer, ip in self.chats.items() if ip in self.playing])
        if word == "kick" and text:
            return self.kick(text)
        return HELP

    def kick(self, name):
        players = {writer: self.names.get(ip, "?") for writer, ip in self.chats.items()}
        targets = [writer for writer, player in players.items() if player.lower() == name.lower()]
        if not targets:
            return f"Joueur inconnu : {name}. Connectes : {', '.join(players.values()) or 'personne'}"
        if any(game["texts"]["NOM"].lower() == name.lower() for game in self.games.values()):
            return f"{name} heberge une partie : le jeu ne permet pas de virer l'hote"
        return self.send(ET.Element("KILL"), targets)


def read_commands(lobby, loop):
    """Tourne dans son propre thread : asyncio ne sait pas lire le clavier sous Windows."""
    for line in filter(str.strip, sys.stdin):
        loop.call_soon_threadsafe(lambda line=line: log.info("%s", lobby.command(line)))


async def run(address, maps, db_path):
    lobby = Lobby(address, maps, db_path)
    servers = await lobby.serve()
    log.info("Serveur pret, %d map(s). Dans data/config.ini de chaque joueur, sous [server_xml] :", len(maps))
    log.info("%s:%d", address, HTTP_PORT)
    log.info("Ctrl+C pour arreter. %s", HELP)
    threading.Thread(target=read_commands, args=(lobby, asyncio.get_running_loop()), daemon=True).start()
    await asyncio.gather(*(server.serve_forever() for server in servers))


def main():
    parser = argparse.ArgumentParser(description="Serveur d'accueil pour AfterRomu")
    parser.add_argument("adresse", type=ipaddress.IPv4Address, help="adresse VPN de ce PC, par exemple 100.64.0.5")
    address = parser.parse_args().adresse
    if address.is_unspecified:
        parser.error(f"{address} exposerait le serveur partout : donne l'adresse VPN de ce PC")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    folder = Path(__file__).resolve().parent
    maps_file = folder / "maps.txt"
    maps = read_maps(maps_file) if maps_file.exists() else []
    if not maps:
        sys.exit(f"Il faut au moins une map dans {maps_file}, une par ligne")
    try:
        asyncio.run(run(str(address), maps, folder / "romu.db"))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        sys.exit(
            f"Impossible d'ecouter sur {address}, ports {HTTP_PORT} et {CHAT_PORT} : {error}\n"
            "Verifie que le VPN est lance, que c'est bien l'adresse de ce PC et que le script ne tourne pas deja."
        )


if __name__ == "__main__":
    main()
