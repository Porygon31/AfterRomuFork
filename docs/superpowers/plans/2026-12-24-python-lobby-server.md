# Python Lobby Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One Python script that replaces the dead RomuStrike site and chat for a group of friends on a VPN.

**Architecture:** One `Lobby` class on one `asyncio` thread. It answers the game's HTTP requests on 8080 and relays the chat on 2001. Accounts and scores are in SQLite, running games in memory.

**Tech Stack:** Python 3.9+, standard library only, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-24-python-lobby-server-design.md`

## Global Constraints

- Runs on Linux and Windows. Nothing to install besides Python.
- Listens only on the address given on the command line.
- Every HTTP reply is valid ASCII XML and respects the size table of the spec.
- No change to the C++ code.

## Review Focus

1. `maps.txt` written by PowerShell (UTF-16) or Notepad (UTF-8 with BOM): read normally. Task 1.
2. A chat message split over several packets, or two in one packet: each relayed once. Task 2.
3. A player whose connection drops during a broadcast: the others still get the message. Task 2.
4. The same pseudo typed with another case: same account, not a second one. Task 1.
5. Wrong address, or port already used: a clear message, not a traceback. Task 3.

### Task 1: Site

**Files:** Create `server/romu_server.py`, `server/test_romu_server.py`, `server/.gitignore` (`romu.db`, `maps.txt`)

**Interfaces, produces:**
- `decrypt(crypt: str) -> dict[str, str]`
- `read_maps(path: Path) -> list[str]`
- `Lobby(address: str, maps: list[str], db_path)`
- `Lobby.reply(params: dict[str, str], ip: str) -> bytes`
- `Lobby.serve(http_port=8080, chat_port=2001)`: coroutine, returns the two `asyncio` servers

- [x] Write the failing tests: account created, reconnection, wrong password, pseudo case, invalid pseudo, game listed then removed (closed, replaced), someone else's game not removable, score kept after restart, oversized fields cut, invalid requests answered with `<root/>`, no-cache header, `maps.txt` encodings
- [x] Run `python3 -m unittest discover -s server`: they fail because the script is missing
- [x] Implement, run again: all pass
- [x] Commit `feature: Add Python lobby server`

### Task 2: Chat

**Interfaces, consumes:** `Lobby`. **Produces:** `CHAT_TIMEOUT = 90` (module constant)

- [x] Write the failing tests: message relayed to everyone including the sender, `<` and `&` escaped, split and grouped packets, dropped player, host's game removed when his chat closes or stays silent
- [x] Run, watch them fail, implement, run again: all pass
- [x] Commit `feature: Add chat relay to the lobby server`

### Task 3: Command line, Windows and README

- [x] Write the failing tests: address not on this machine, missing `maps.txt`. Exit code 1 and one readable line, no traceback
- [x] Implement `main()`, run the whole suite on Linux and with Windows Python under Wine
- [x] Add a README section: start on Linux and Windows, `maps.txt`, game config, limits
- [x] Commit `feature: Add lobby server command line and documentation`
