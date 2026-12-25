# AfterRomu

AfterRomu is an unofficial source port and modernization of the RomuStrike
v140 version.

## Building

AfterRomu is currently dependent on the following tools and libraries:

- FreeGLUT
- CMake (for Windows)
- Visual Studio 2026
- DirectX 8
- Windows SDK
- MSXMLv4 SP2 SDK

### Building Dependencies

AfterRomu needs some configuration before being able to be built.

#### Git Submodules

Before building the dependencies, make sure to update the Git submodules:

```powershell
> git submodule update --init --recursive
```

This will ensure that all the necessary submodules are properly checked out
and ready for building.

#### FreeGLUT

To build FreeGLUT, you'll need to have CMake installed on your Windows system.
This can be done using Winget or Chocolatery.

Follow these steps:
1. Open a PowerShell or Command Prompt window and navigate to the `freeglut`
   directory.
2. Create a new `build` directory and change into it:
   ```powershell
   > cd 3rdparty/freeglut
   > mkdir build && cd build
   ```
3. Generate the project files for Visual Studio 2022 (32-bit):
   ```powershell
   > cmake .. -G "Visual Studio 18 2026" -A Win32
   ```
4. Open the generated `freeglut.sln` solution file in Visual Studio 2022.
5. In Visual Studio, select "Build" and then "Build ALL_BUILD" to compile the
FreeGLUT library.

After completing these steps, you should have the necessary FreeGLUT library
built and ready to use in your AfterRomu project.

### Building AfterRomu

#### Using Visual Studio

To build AfterRomu, follow these steps:

1. Open the `AfterRS.sln` solution file in Visual Studio 2026.
2. In the Visual Studio menu, go to "Build" and select "Build AfterRS" to
   build both the debug and release versions of the AfterRomu application.

After the build process is complete, you should have the AfterRomu executable
ready to run.

#### Using CLI (Experimental)

A script exists to build the game with only a PowerShell script, Visual Studio
is still recommended for now:

```powershell
# Build Debug and release
.\tools\build_manual.ps1 .\AfterRS.sln
# Build Release ARS
.\tools\build_manual.ps1 .\AfterRS.sln -Release
# Build Debug ARS
.\tools\build_manual.ps1 .\AfterRS.sln -DebugBuild
# Build Debug ARS with warnings and output silenced for quick iteration
.\tools\build_manual.ps1 .\AfterRS.sln -DebugBuild -ErrorsOnly
```

## Playing online with friends

The original RomuStrike site is gone. `server/romu_server.py` replaces it for a
group of friends: website, accounts, game list, scores and chat. It runs on
Windows and Linux and only needs [Python](https://www.python.org/downloads/) 3.9 or newer.

Matches go directly from one player to another, not through this script. A VPN
such as [Tailscale](https://tailscale.com/) lets every PC reach the others
without opening ports on the router. **Try a LAN game over the VPN first**: if
that does not work, the online menu will not work either.

On the PC running the server:

1. Create `server/maps.txt` with the maps that every player has, one per line.
   In PowerShell, from the game folder:
   ```powershell
   > (Get-ChildItem data\map\*.wad).BaseName > C:\path\to\AfterRomu\server\maps.txt
   ```
2. Start the server with the VPN address of that PC (`tailscale ip -4`):
   ```powershell
   # Windows
   > py server\romu_server.py 100.64.0.5
   ```
   ```bash
   # Linux
   python3 server/romu_server.py 100.64.0.5
   ```
   Allow Python in the firewall if asked: it uses TCP ports 8080 and 2001.

On every player's PC:

1. Open the website, for example `http://100.64.0.5:8080`, and create an account
   on the "Inscription" page. The game itself does not create accounts.
2. In `data/config.ini`, replace the line below `[server_xml]` with the server
   address and its port, for example `100.64.0.5:8080`.
3. Check that `data/mp3/vito_1.mp3` exists. Without it the game tries to
   download it and may crash. Any MP3 renamed that way works.
4. Allow the game in the Windows firewall.
5. Start the game and log in with the same name and password.

### Website

Four pages, at the address of the server: home, running games, ranking and
sign-up. The files are in `server/site/`. They are read again on each visit, so
save and press F5 to see a change, without restarting the server.

- News: edit `accueil.html`.
- Colors and fonts: edit `style.css`.
- Words starting with `$`, such as `$joueurs`, are filled in by the server.

A score point is a kill. Deaths are counted since the website was added, only
when another player causes them.

### Moderation

Type these commands in the server window:

| Command | Effect |
|---|---|
| `kick NAME` | Throws a player out of the match (they can come back). Does not work on the host |
| `night on` / `night off` | Players in a match turn into ratman and cannot shoot |
| `storm on` / `storm off` | Starts or stops the storm for everyone |
| `scroll TEXT` | Scrolling text, 150 characters at most |
| `say TEXT` | Chat message from `SERVEUR` |

`night` only reaches players who are in a match: the game would crash in the
menu. If someone leaves during the night, type `night off` again once they are back
in a match.

### Good to know

- Names: 1 to 15 letters, digits, `_`, `.` or `-`. Passwords: 1 to 10
  characters, the game only types capitals, digits, `.`, `_`, `-` and `@`. Game
  descriptions: no accent or `&`.
- After restarting the server, restart the game on every PC: the game never
  reconnects to the chat by itself.
- Accounts and scores are in `server/romu.db`. Delete it to start over.

Run the tests with `python -m unittest discover -s server`.

## Formatting the code

A clang-format config is available for formating.

For Windows, install the package `llvm` on Chocolatery then run:
```powershell
cd src && Get-ChildItem -Recurse -Include *.cpp, *.c, *.h, *.hpp | ForEach-Object { clang-format -i $_.FullName }
```

## Debugger (Experimental)

You need to modify your Windows SDK installation to enable this feature.
(Search for "Windows Development Kit", select "Modify," and add "Windows Debugger.")

Then run:
```powershell
.\tools\run_debugger.ps1
```
The debugger starts automatically when a debug build is created.

## License

The source code for RomuStrike includes code from the following sources:
- The "HL Rendering Engine", a minimal engine inspired by Half-Life, created
  by Bart Sekura

Additionally, the repository includes utility libraries provided by Nate Miller,
which are licensed under the GPLv2+ license.
