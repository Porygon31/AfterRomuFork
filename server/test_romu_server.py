"""Joue le role du jeu face au serveur. Lancer : python -m unittest discover -s server"""

import asyncio
import contextlib
import io
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import xml.etree.ElementTree as ET
from pathlib import Path

import romu_server


def crypt(query, key=1):
    """Copie de CXmlMessaging::Crypt (src/xmlmessaging.cpp)."""
    key = key.to_bytes(4, "little")
    data = f"{query}&LAVERSION=140".encode("cp1252")
    return "1" + "".join(f"{byte ^ key[i % 4]:02X}" for i, byte in enumerate(data))


class ServerCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test.db"
        await self.start()

    async def start(self, maps=("romu2", "sniper_2")):
        self.lobby = romu_server.Lobby("127.0.0.1", list(maps), self.db)
        self.servers = await self.lobby.serve(http_port=0, chat_port=0)
        self.http_port, self.chat_port = (s.sockets[0].getsockname()[1] for s in self.servers)

    async def asyncTearDown(self):
        for server in self.servers:
            server.close()
        self.lobby.db.close()

    async def raw(self, path, ip="127.0.0.1"):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.http_port, local_addr=(ip, 0))
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii"))
        answer = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        head, _, body = answer.partition(b"\r\n\r\n")
        return head.decode("ascii"), body

    async def ask(self, query, ip="127.0.0.1"):
        _, body = await self.raw("/script/romustrike/xml_layer.php?crypt=" + crypt(query), ip)
        body.decode("ascii")
        return ET.fromstring(body)

    def accounts(self):
        return [name for name, in self.lobby.db.execute("SELECT name FROM players")]

    async def get_id(self, name="Bob", password="SECRET"):
        root = await self.ask(f"method=get_id&LELOGIN={name}&LEPASS={password}&LESOFT=2")
        return int(root.findtext("ID_PLAYER"))

    async def login(self, name="Bob"):
        """S'inscrit sur le site au besoin, puis se connecte dans le jeu."""
        self.lobby.sign_up({"pseudo": name, "passe": "SECRET"})
        return await self.get_id(name)

    async def host(self, player, password="SECRET", game_map="romu2", desc="Salut"):
        root = await self.ask(
            f"method=set_server&LENUM={player}&LEPASS={password}&LESOFT=2&LECOMMENT={game_map}&MAX_PLAYERS=8"
            f"&CFT=1&CLE_TOURNOIS=0&ROUND=0&MD5=abc&DESC={desc}&PRIVEE=0&ARMES=***"
        )
        return int(root.text)

    async def games(self, player, password="SECRET"):
        return list(await self.ask(
            f"method=get_server&LENUM={player}&LEPASS={password}&LESOFT=2&CLE_TOURNOIS=0&ROUND=0"))

    async def enter(self, name, ip):
        player = await self.login(name)
        await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=SECRET&LAMAC=0", ip)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.chat_port, local_addr=(ip, 0))
        self.addCleanup(writer.close)
        while ip not in self.lobby.chats.values():
            await asyncio.sleep(0.01)
        return reader, writer

    async def play(self, method, name="Bob", ip="127.0.0.2"):
        player = await self.login(name)
        await self.ask(f"method={method}&LENUM={player}&LEPASS=SECRET&LESOFT=2&SERVERID=1&LESCORE=0", ip)


class AccountTest(ServerCase):
    async def test_same_account_at_each_login(self):
        first = await self.login()
        self.assertGreater(first, 0)
        self.assertEqual(await self.get_id(), first)

    async def test_unknown_login_is_refused_and_creates_nothing(self):
        self.assertEqual(await self.get_id(), 0)
        self.assertEqual(self.accounts(), [])

    async def test_wrong_password_is_refused(self):
        await self.login()
        for password in ("WRONG", ""):
            self.assertEqual(await self.get_id(password=password), 0)

    async def test_login_ignores_case(self):
        self.assertEqual(await self.login("Bob"), await self.get_id("bOB"))

    async def test_password_is_not_stored_in_clear(self):
        await self.login()
        self.assertNotIn(b"SECRET", self.db.read_bytes())

    async def test_player_info(self):
        player = await self.login()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=SECRET&LAMAC=00-11")
        expected = {"NAME": "Bob", "ERROR": "0", "VALIDE": "1", "IS_OP": "0", "SCORE": "0", "ROMUCHAT": "127.0.0.1"}
        self.assertEqual({tag: info.findtext(tag) for tag in expected}, expected)

    async def test_player_info_with_wrong_password_is_an_error(self):
        player = await self.login()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=wrong&LAMAC=00-11")
        self.assertEqual(info.findtext("ERROR"), "1")
        self.assertIsNone(info.find("NAME"))

    async def test_score_survives_a_restart(self):
        player = await self.login()
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=SECRET&LESCORE=42&LAPARTIE=1&KILLER=3")
        await self.asyncTearDown()
        await self.start()
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=SECRET&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "42")
        self.assertIn("Bob 42", info.findtext("STATS"))

    async def test_score_needs_the_right_password(self):
        player = await self.login()
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=wrong&LESCORE=42&LAPARTIE=1&KILLER=3")
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=SECRET&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "0")


class KeyTest(unittest.TestCase):
    def test_any_game_key_is_found(self):
        for key in (1, 0, 0x12345678, 0x7F7F7F7F):
            params = romu_server.decrypt(crypt("method=get_id&LELOGIN=Bob&LEPASS=SECRET", key))
            expected = {"method": "get_id", "LELOGIN": "Bob", "LEPASS": "SECRET", "LAVERSION": "140"}
            self.assertEqual(params, expected, hex(key))


class GameListTest(ServerCase):
    async def test_hosted_game_is_seen_by_another_player(self):
        bob, eve = await self.login("Bob"), await self.login("Eve")
        game_id = await self.host(bob)
        self.assertGreater(game_id, 0)
        (game,) = await self.games(eve)
        self.assertEqual(game.attrib, {"IP": "127.0.0.1", "SERVERID": str(game_id), "PLAYERID": str(bob)})
        self.assertEqual(game.findtext("NOM"), "Bob")
        self.assertEqual(game.findtext("MAP"), "romu2")
        self.assertIn("romu2", game.findtext("COMMENT"))
        self.assertEqual(game.findtext("DESC"), "Salut")
        self.assertEqual(game.findtext("MD5"), "abc")
        self.assertIsNotNone(game.find("VERSION"))
        joined = await self.ask(f"method=joinserver&LENUM={eve}&LEPASS=SECRET&LESOFT=2&SERVERID={game_id}")
        self.assertEqual(joined.text, str(game_id))

    async def test_host_closes_his_game(self):
        bob = await self.login()
        game_id = await self.host(bob)
        await self.ask(f"method=delete_server&LENUM={bob}&LEPASS=SECRET&CLE_SERVEUR={game_id}")
        self.assertEqual(await self.games(bob), [])

    async def test_new_game_replaces_the_previous_one(self):
        bob = await self.login()
        await self.host(bob)
        second = await self.host(bob, game_map="sniper_2")
        self.assertEqual([g.get("SERVERID") for g in await self.games(bob)], [str(second)])

    async def test_nobody_else_can_close_a_game(self):
        bob, eve = await self.login("Bob"), await self.login("Eve")
        game_id = await self.host(bob)
        await self.ask(f"method=delete_server&LENUM={eve}&LEPASS=SECRET&CLE_SERVEUR={game_id}")
        self.assertEqual(len(await self.games(bob)), 1)

    async def test_wrong_password_cannot_host_or_list(self):
        bob = await self.login()
        self.assertEqual(await self.host(bob, password="wrong"), 0)
        await self.host(bob)
        self.assertEqual(await self.games(bob, password="wrong"), [])

    async def test_oversized_fields_are_cut(self):
        bob = await self.login()
        await self.host(bob, game_map="m" * 300, desc="d" * 300)
        (game,) = await self.games(bob)
        self.assertEqual(len(game.findtext("MAP")), 40)
        self.assertLessEqual(len(game.findtext("COMMENT")), 60)
        self.assertEqual(len(game.findtext("DESC")), 100)

    async def test_control_characters_do_not_break_the_list(self):
        bob = await self.login()
        await self.host(bob, desc="a\x01b<c>")
        (game,) = await self.games(bob)
        self.assertEqual(game.findtext("DESC"), "ab<c>")


class ContentTest(ServerCase):
    async def test_map_list(self):
        bob = await self.login()
        maps = await self.ask(f"method=get_map&LENUM={bob}&LEPASS=SECRET&LESOFT=2")
        self.assertEqual([m.findtext("NAME") for m in maps], ["romu2", "sniper_2"])
        self.assertEqual([m.findtext("WADMD5") for m in maps], ["", ""])
        self.assertEqual([m.findtext("BSPMD5") for m in maps], ["", ""])

    async def test_music_list_is_never_empty(self):
        bob = await self.login()
        (music,) = await self.ask(f"method=get_mp3&LENUM={bob}&LEPASS=SECRET&LESOFT=2")
        self.assertEqual((music.findtext("NAME"), music.findtext("ID")), ("vito_1", "1"))

    async def test_long_texts_fit_in_the_game(self):
        for i in range(12):
            player = await self.login(f"joueur_numero_{i}"[:15])
            await self.ask(f"method=score_plus&LENUM={player}&LEPASS=SECRET&LESCORE={2 * 10**9 + i}&LAPARTIE=1")
        info = await self.ask(f"method=info_joueur&LENUM={player}&LEPASS=SECRET&LAMAC=00-11")
        for tag in ("PANEL", "STATS", "SCROLL"):
            self.assertLessEqual(len(info.findtext(tag)), 400, tag)

    async def test_invalid_requests_get_an_empty_document(self):
        page = "/script/romustrike/xml_layer.php"
        for path in ("/nimporte", "/romustrike/map/romu2.exe", "/site/page.html", "/../romu_server.py",
                     page, page + "?crypt=", page + "?crypt=1ZZ", page + "?crypt=123",
                     page + "?crypt=" + crypt("method=get_tournois&LENUM=1&LEPASS=x"),
                     page + "?crypt=" + crypt("method=score_plus&LENUM=abc&LEPASS=x&LESCORE=zz")):
            _, body = await self.raw(path)
            root = ET.fromstring(body)
            self.assertEqual((root.tag, len(root), root.text), ("root", 0, None), path)

    async def test_invalid_number_does_not_break_a_valid_player(self):
        bob = await self.login()
        for value in ("zz", "", "9" * 30):
            await self.ask(f"method=score_plus&LENUM={bob}&LEPASS=SECRET&LESCORE={value}&LAPARTIE=1")
        info = await self.ask(f"method=info_joueur&LENUM={bob}&LEPASS=SECRET&LAMAC=00-11")
        self.assertEqual(info.findtext("SCORE"), "0")

    async def test_replies_are_never_cached(self):
        for path in ("/", "/style.css", "/script/romustrike/xml_layer.php"):
            head, _ = await self.raw(path)
            self.assertIn("200 OK", head)
            self.assertIn("Cache-Control: no-store", head)


class ChatTest(ServerCase):
    async def connect(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.chat_port)
        self.addCleanup(writer.close)
        writer.write(b"<who><pseudo>Bob</pseudo><site>Liste des parties</site><score>0</score></who>\0")
        while len(self.lobby.chats) < self.expected + 1:
            await asyncio.sleep(0.01)
        self.expected += 1
        return reader, writer

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.expected = 0

    async def receive(self, reader):
        data = await asyncio.wait_for(reader.readuntil(b"\0"), 5)
        root = ET.fromstring(data[:-1].decode("ascii"))
        self.assertEqual(root.tag, "racine")
        return root.findtext("pseudo"), root.findtext("msg")

    async def wait_until_no_game(self):
        async def poll():
            while self.lobby.games:
                await asyncio.sleep(0.01)
        await asyncio.wait_for(poll(), 5)

    async def test_message_reaches_everyone_and_the_sender(self):
        (bob, bob_out), (eve, _) = await self.connect(), await self.connect()
        bob_out.write("<racine><pseudo>Bob</pseudo><msg>1 < 2 & \xe9t\xe9</msg></racine>\0".encode("cp1252"))
        for reader in (bob, eve):
            self.assertEqual(await self.receive(reader), ("Bob", "1 < 2 & \xe9t\xe9"))

    async def test_split_and_grouped_packets(self):
        bob, bob_out = await self.connect()
        message = b"<racine><pseudo>Bob</pseudo><msg>%d</msg></racine>\0"
        bob_out.write((message % 1)[:20])
        await bob_out.drain()
        await asyncio.sleep(0.05)
        bob_out.write((message % 1)[20:] + message % 2)
        self.assertEqual([await self.receive(bob), await self.receive(bob)], [("Bob", "1"), ("Bob", "2")])

    async def test_long_message_is_cut(self):
        bob, bob_out = await self.connect()
        bob_out.write(b"<racine><pseudo>" + b"B" * 500 + b"</pseudo><msg>" + b"x" * 5000 + b"</msg></racine>\0")
        self.assertEqual(await self.receive(bob), ("B" * 15, "x" * 200))

    async def test_dropped_player_does_not_block_the_others(self):
        (bob, bob_out), (_, eve_out) = await self.connect(), await self.connect()
        eve_out.transport.abort()
        for i in range(3):
            bob_out.write(b"<racine><pseudo>Bob</pseudo><msg>%d</msg></racine>\0" % i)
            self.assertEqual(await self.receive(bob), ("Bob", str(i)))

    async def test_endless_message_closes_the_connection(self):
        bob, bob_out = await self.connect()
        bob_out.write(b"x" * 200_000)
        with self.assertRaises((asyncio.IncompleteReadError, ConnectionError)):
            await self.receive(bob)

    async def test_game_disappears_with_the_host(self):
        _, bob_out = await self.connect()
        await self.host(await self.login())
        self.assertEqual(len(self.lobby.games), 1)
        bob_out.close()
        await self.wait_until_no_game()

    async def test_game_stays_if_the_host_is_still_connected_elsewhere(self):
        (_, old_out), _ = await self.connect(), await self.connect()
        await self.host(await self.login())
        old_out.close()
        while len(self.lobby.chats) > 1:
            await asyncio.sleep(0.01)
        self.assertEqual(len(self.lobby.games), 1)

    async def test_silent_host_is_dropped(self):
        _, bob_out = await self.connect()
        await self.host(await self.login())
        self.assertEqual(len(self.lobby.games), 1)
        with unittest.mock.patch.object(romu_server, "CHAT_TIMEOUT", 0.2):
            bob_out.write(b"<who></who>\0")  # le delai suivant part de ce message
            await self.wait_until_no_game()


class ModerationTest(ServerCase):
    """Bob et Eve ont chacun leur adresse, comme sur un VPN."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.bob, self.bob_out = await self.enter("Bob", "127.0.0.2")
        self.eve, self.eve_out = await self.enter("Eve", "127.0.0.3")

    async def receive(self, reader):
        return (await asyncio.wait_for(reader.readuntil(b"\0"), 5))[:-1].decode("ascii")

    async def assert_nothing_but(self, reader, *messages):
        """Un dernier message sert de repere : rien d'autre ne doit etre arrive avant."""
        self.lobby.command("say fin")
        for message in messages + ("<racine><pseudo>SERVEUR</pseudo><msg>fin</msg></racine>",):
            self.assertEqual(await self.receive(reader), message)

    async def test_say_reaches_everyone(self):
        self.lobby.command("say Pause de 5 min\n")
        for reader in (self.bob, self.eve):
            self.assertEqual(
                await self.receive(reader), "<racine><pseudo>SERVEUR</pseudo><msg>Pause de 5 min</msg></racine>")

    async def test_scroll_uses_the_line_tag_and_is_cut(self):
        self.lobby.command("scroll " + "x" * 500)
        self.assertEqual(await self.receive(self.bob), f"<SCROLL><LINE>{'x' * 150}</LINE></SCROLL>")

    async def test_storm_values_are_reversed_in_the_game(self):
        self.lobby.command("storm ON")
        self.lobby.command("storm off")
        await self.assert_nothing_but(self.eve, "<STORM>0</STORM>", "<STORM>1</STORM>")

    async def test_night_only_reaches_players_in_a_match(self):
        await self.play("joinserver")
        self.lobby.command("night on")
        self.lobby.command("night off")
        await self.assert_nothing_but(self.bob, "<NIGHT>1</NIGHT>", "<NIGHT>0</NIGHT>")
        await self.assert_nothing_but(self.eve)

    async def test_night_does_not_reach_a_player_who_left_the_match(self):
        await self.play("joinserver")
        await self.play("quitter_server")
        self.lobby.command("night on")
        await self.assert_nothing_but(self.bob)

    async def test_status_messages_tell_who_is_in_a_match(self):
        playing = b"<who><pseudo>Bob</pseudo><map>romu2</map><life>100</life><id_player>1</id_player></who>\0"
        for status, expected in ((playing, {"127.0.0.2"}), (b"<who><pseudo>Bob</pseudo></who>\0", set())):
            self.bob_out.write(status)
            async def poll():
                while self.lobby.playing != expected:
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(poll(), 5)

    async def test_disconnected_player_is_not_in_a_match_when_he_returns(self):
        await self.play("joinserver")
        self.bob_out.close()
        while "127.0.0.2" in self.lobby.chats.values():
            await asyncio.sleep(0.01)
        bob, _ = await self.enter("Bob", "127.0.0.2")
        self.lobby.command("night on")
        await self.assert_nothing_but(bob)

    async def test_kick_only_reaches_the_named_player(self):
        self.lobby.command("/KICK bob")
        await self.assert_nothing_but(self.bob, "<KILL />")
        await self.assert_nothing_but(self.eve)

    async def test_kick_unknown_player_lists_the_others(self):
        answer = self.lobby.command("kick Zoe")
        self.assertIn("Bob", answer)
        self.assertIn("Eve", answer)
        await self.assert_nothing_but(self.bob)

    async def test_host_cannot_be_kicked(self):
        await self.host(await self.login("Bob"))
        self.assertIn("heberge", self.lobby.command("kick bob"))
        await self.assert_nothing_but(self.bob)

    async def test_unknown_or_incomplete_commands_show_the_help(self):
        for line in ("dance", "kick", "say", "scroll  ", "night", "night maybe", "storm 1"):
            self.assertIn("night on", self.lobby.command(line), line)
        await self.assert_nothing_but(self.bob)

    async def test_commands_are_read_from_the_server_window(self):
        with unittest.mock.patch("sys.stdin", io.StringIO("say un\n\nsay deux\n")), self.assertLogs("romu") as logs:
            await asyncio.to_thread(romu_server.read_commands, self.lobby, asyncio.get_running_loop())
            self.assertIn("<msg>un</msg>", await self.receive(self.bob))
            self.assertIn("<msg>deux</msg>", await self.receive(self.bob))
        self.assertEqual(len(logs.output), 2)  # rien pour la ligne vide


class SiteTest(ServerCase):
    async def page(self, path):
        head, body = await self.raw(path)
        self.assertIn("200 OK", head)
        self.assertIn("Content-Type: text/html; charset=utf-8", head)
        return body.decode("utf-8")

    def copy_site(self):
        """Pages modifiables par un test, sans toucher aux vraies."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        site = Path(folder.name) / "site"
        shutil.copytree(romu_server.SITE, site, copy_function=shutil.copyfile)  # Wine n'a pas CopyFile2
        patch = unittest.mock.patch.object(romu_server, "SITE", site)
        patch.start()
        self.addCleanup(patch.stop)
        return site

    async def test_home_page_addresses(self):
        for path in ("/", "/index.php", "/index.php?lang=FR&selmenu=1"):
            self.assertIn("En ligne : personne", await self.page(path), path)

    async def test_style_sheet(self):
        head, body = await self.raw("/style.css")
        self.assertIn("Content-Type: text/css; charset=utf-8", head)
        self.assertIn(b"body", body)

    async def test_home_page_lists_each_connected_player_once(self):
        await self.enter("Eve", "127.0.0.3")
        await self.enter("Bob", "127.0.0.2")
        await self.enter("Bob", "127.0.0.2")
        await self.play("joinserver")
        self.assertIn("En ligne : Bob (en match), Eve (au menu)", await self.page("/"))

    async def test_running_games(self):
        bob = await self.login()
        game = await self.host(bob, game_map="sniper_2")
        page = await self.page("/serveurs.php")
        opened = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"
        self.assertRegex(
            page, f"<tr><td>Bob</td><td>{opened}</td><td>140</td><td>sniper_2</td><td>CTF 8j</td></tr>")
        self.assertNotIn("Aucune partie", page)
        await self.ask(f"method=delete_server&LENUM={bob}&LEPASS=SECRET&CLE_SERVEUR={game}")
        page = await self.page("/serveurs.php")
        self.assertNotIn("sniper_2", page)
        self.assertIn("Aucune partie", page)

    async def test_player_text_stays_text(self):
        bob = await self.login()
        for game_map, shown in (("<script>", "&lt;script&gt;"), ("$contenu", "$contenu")):
            await self.host(bob, game_map=game_map)
            page = await self.page("/serveurs.php")
            self.assertIn(f"<td>{shown}</td>", page)
            self.assertNotIn("<script>", page)

    async def test_edited_page_shows_without_a_restart_whatever_the_editor(self):
        site = self.copy_site()
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            (site / "accueil.html").write_bytes(f"<p>\xc9t\xe9 {encoding} \xe0 10$ : $joueurs</p>".encode(encoding))
            self.assertIn(f"<p>\xc9t\xe9 {encoding} \xe0 10$ : personne</p>", await self.page("/"))

    async def test_missing_page_does_not_stop_the_game(self):
        (self.copy_site() / "serveurs.html").unlink()
        with self.assertLogs("romu", "ERROR") as logs:
            head, _ = await self.raw("/serveurs.php")
        self.assertIn("500", head.splitlines()[0])
        self.assertIn("serveurs.html", logs.output[0])
        self.assertGreater(await self.login(), 0)

    async def score(self, name, kills, deaths):
        player = await self.login(name)
        for _ in range(deaths):
            await self.ask(f"method=score_plus&LENUM={player}&LEPASS=SECRET&LESCORE={kills}&LAPARTIE=1&KILLED=1")
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=SECRET&LESCORE={kills}&LAPARTIE=1&KILLER=1")
        await self.ask(
            f"method=quitter_server&LENUM={player}&LEPASS=SECRET&LESCORE={kills}&LAPARTIE=1&KILLER=1&KILLED=9")

    async def ranking(self):
        return re.findall(r"<tr><td>(.*)</td></tr>", (await self.page("/classement.php")).replace("</td><td>", " "))

    async def test_ranking(self):
        await self.login("Rien")
        for name, kills, deaths in (("Zoe", 5, 2), ("Bob", 5, 0), ("Ada", 5, 2), ("VIPER", 120, 9), ("Cible", 0, 1)):
            await self.score(name, kills, deaths)
        self.assertEqual(
            await self.ranking(),
            ["1 VIPER 120 9 13.33", "2 Bob 5 0 -", "3 Ada 5 2 2.50", "4 Zoe 5 2 2.50", "5 Cible 0 1 0.00"])

    async def test_ranking_without_any_score(self):
        self.assertIn("Aucun score", await self.page("/classement.php"))

    async def test_wrong_password_adds_no_death(self):
        player = await self.login()
        await self.ask(f"method=score_plus&LENUM={player}&LEPASS=wrong&LESCORE=0&LAPARTIE=1&KILLED=1")
        self.assertEqual(await self.ranking(), [])

    async def test_database_from_before_the_website_is_kept(self):
        await self.score("Bob", 42, 1)
        await self.asyncTearDown()
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                ALTER TABLE players RENAME TO recent;
                CREATE TABLE players (id INTEGER PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE,
                    salt BLOB, hash BLOB, score INTEGER DEFAULT 0);
                INSERT INTO players SELECT id, name, salt, hash, score FROM recent;
                DROP TABLE recent;
            """)
        await self.start()
        self.assertEqual(await self.ranking(), ["1 Bob 42 0 -"])
        await self.score("Bob", 42, 2)
        self.assertEqual(await self.ranking(), ["1 Bob 42 2 21.00"])

    async def post(self, body, headers=None):
        """Envoie le formulaire comme un navigateur et renvoie le message affiche."""
        headers = f"content-length: {len(body)}\r\n" if headers is None else headers
        reader, writer = await asyncio.open_connection("127.0.0.1", self.http_port)
        self.addCleanup(writer.close)
        writer.write(f"POST /inscription.php HTTP/1.1\r\n{headers}\r\n{body}".encode("ascii"))
        answer = (await asyncio.wait_for(reader.read(), 5)).decode("utf-8")
        return re.search(r'<p class="message">(.*)</p>', answer)[1]

    async def test_sign_up_then_log_in_the_game(self):
        self.assertIn("Compte Bob cr\xe9\xe9", await self.post("pseudo=Bob&passe=monpass.1"))
        self.assertGreater(await self.get_id("BOB", "MONPASS.1"), 0)

    async def test_empty_form_shows_no_message(self):
        page = await self.page("/inscription.php")
        self.assertIn('<form method="post"', page)
        self.assertNotIn('class="message"', page)

    async def test_taken_name_keeps_its_password(self):
        await self.login("Bob")
        self.assertIn("d\xe9j\xe0 pris", await self.post("pseudo=bOB&passe=AUTRE"))
        self.assertGreater(await self.get_id("Bob", "SECRET"), 0)
        self.assertEqual(self.accounts(), ["Bob"])

    async def test_refused_names(self):
        for name in ("", "a" * 16, "%3Cb%3E", "a+b", "%C3%A9t%C3%A9"):
            self.assertIn("Pseudo refus\xe9", await self.post(f"pseudo={name}&passe=SECRET"), name)
        self.assertEqual(self.accounts(), [])

    async def test_refused_passwords(self):
        for password in ("", "A" * 11, "MON+PASS", "%C3%A9t%C3%A9", "A%26B", "A%3DB", "A%2CB"):
            self.assertIn("Mot de passe refus\xe9", await self.post(f"pseudo=Bob&passe={password}"), password)
        self.assertEqual(self.accounts(), [])

    async def test_strange_forms_do_not_stop_the_game(self):
        for headers in ("", "content-length: abc\r\n", "content-length: 0\r\n"):
            self.assertIn("Pseudo refus\xe9", await self.post("", headers))
        # trop gros : lu jusqu'a 2000 octets, puis refuse sans attendre la suite
        self.assertIn(
            "refus\xe9", await self.post("pseudo=Bob&passe=" + "A" * 5000, "Content-Length: 999999999\r\n"))
        # annonce plus d'octets que ce qui arrive
        reader, writer = await asyncio.open_connection("127.0.0.1", self.http_port)
        writer.write(b"POST /inscription.php HTTP/1.1\r\nContent-Length: 50\r\n\r\npseudo=Bob&passe=SECRET")
        writer.write_eof()
        self.assertEqual(await asyncio.wait_for(reader.read(), 5), b"")
        writer.close()
        self.assertEqual(self.accounts(), [])
        self.assertGreater(await self.login(), 0)

    async def test_every_link_of_the_menu_works(self):
        links = set(re.findall(r'href="(/[^"]*)"', await self.page("/")))
        self.assertGreaterEqual(len(links), 5)
        for link in links:
            head, _ = await self.raw(link)
            self.assertIn("200 OK", head, link)
            self.assertNotIn("text/xml", head, link)


class MapsFileTest(unittest.TestCase):
    def read(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "maps.txt"
            path.write_bytes(data)
            return romu_server.read_maps(path)

    def test_every_windows_encoding_and_wad_suffix(self):
        for encoding in ("ascii", "utf-8-sig", "utf-16"):
            data = "romu2.wad\r\nsniper_2\r\n\r\nROMU3.WAD\r\n".encode(encoding)
            self.assertEqual(self.read(data), ["romu2", "sniper_2", "ROMU3"], encoding)

    def test_game_limits(self):
        maps = self.read("\n".join(f"map{i}" for i in range(150)).encode())
        self.assertEqual(len(maps), 100)
        self.assertEqual(self.read(b"m" * 41), [])


class CommandLineTest(unittest.TestCase):
    def run_script(self, address, maps="romu2\n"):
        with tempfile.TemporaryDirectory() as folder:
            script = shutil.copy(romu_server.__file__, folder)
            if maps is not None:
                (Path(folder) / "maps.txt").write_text(maps)
            result = subprocess.run(
                [sys.executable, script, address], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        error = result.stderr.decode("ascii", "replace")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", error)
        return error

    def test_address_of_another_machine(self):
        self.assertIn("203.0.113.7", self.run_script("203.0.113.7"))

    def test_addresses_that_would_expose_or_break_the_server(self):
        for address in ("0.0.0.0", "100.64.0.5:8080", "example.com"):
            self.assertIn(address, self.run_script(address))

    def test_missing_or_empty_maps_file(self):
        for maps in (None, "", "\n\n"):
            self.assertIn("maps.txt", self.run_script("127.0.0.1", maps))


if __name__ == "__main__":
    unittest.main()
