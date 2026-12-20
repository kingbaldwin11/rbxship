# rbxship

Build, test and publish Roblox places from the command line, with no Studio. That covers Linux, CI, and AI agents.

```
rbxship ship        # build → type-check → save → e2e in the real engine → publish, stopping at the first failure
```

- **Real-engine e2e tests with no client.** Your game's client and server modules are bundled into one script with a harness. The harness fakes the local player, keyboard and mouse, the remotes and the DataStore. Roblox's Open Cloud Luau execution then runs it inside a server of your saved place, so physics, raycasts, terrain, UI and your actual game code run for real. The test drives the game like a player (`hold(K.W, 1.5)`, `tap(K.E)`, `check("menu opened", ...)`).
- **Publishing that can't skip the tests.** `save` uploads a version nobody plays, `e2e` tests that version, and `publish` refuses any build that did not pass e2e. Rebuild after a pass and the publish is refused again.
- **A test place for agents and CI.** Point `[test]` at a private copy of your experience, with a key that reaches only that place. Agents and CI save and test there. `RBXSHIP_NO_PUBLISH=1` leaves going live to a person.
- **Content-hashed asset uploads.** Images, meshes and audio are uploaded once, and their ids kept in a lock file your build reads.
- **An MCP server and a Claude Code plugin.** Agents get `build`, `check`, `save`, `e2e`, `run`, `ship`, `publish` and `upload` as tools, under the same rules.
- **Standard library only.** Python 3.11+. rbxship calls Rojo and luau-lsp when you build or check.

## Install

```
pipx install git+https://github.com/kingbaldwin11/rbxship
```

As a Claude Code plugin, which adds the MCP tools and a skill describing the workflow. It runs from the plugin folder, so no pip install is needed:

```
/plugin install rbxship --marketplace kingbaldwin11/rbxship
```

On a fresh machine, cloud agent or CI runner, one line installs Rojo, Lune, luau-lsp, the Roblox types and rbxship:

```
curl -fsSL https://raw.githubusercontent.com/kingbaldwin11/rbxship/main/scripts/setup-tools.sh | sh
```

Otherwise you need [Rojo](https://rojo.space) (or your own build command) and, for `check`, [luau-lsp](https://github.com/JohnnyMorganz/luau-lsp). rbxship looks for them on PATH, in rokit/aftman/foreman folders, or in `tools_dir`.

## Set up a project

```
cd my-game
rbxship init --universe 1234567890 --place 9876543210
```

This writes `rbxship.toml` and a starting harness, `test/e2e.luau`. Then make an Open Cloud API key at [create.roblox.com → Open Cloud → API Keys](https://create.roblox.com/dashboard/credentials):

- **universe-places**: write (save and publish)
- **luau-execution-sessions**: write (e2e and run)
- **asset**: read and write (only for `upload`)
- Limit it to your experience, and keep it out of the repo.

rbxship reads the key from, in order: `RBXSHIP_LIVE_API_KEY` (or `RBXSHIP_TEST_API_KEY`), `RBXSHIP_API_KEY`, the target's `key_file`, or `~/.config/rbxship/<name>.key`.

```toml
name = "my-game"
project = "default.project.json"
output = "build/my-game.rbxl"
# build = "lune run tools/build.luau"    # default: rojo build

[live]
universe = 1234567890
place = 9876543210

[test]                 # optional: a private copy for agents and CI
universe = 1111111111
place = 2222222222
publish = false

[e2e]
harness = "test/e2e.luau"
sources = ["src/shared", "src/client", "src/server"]
timeout = "280s"
pass = "^E2E PASS"
fail = "^E2E FAIL|^ERROR\\b"

[creator]              # owner of uploaded assets
user = 123456

[[assets]]
kind = "images"        # images | decals | models | audio
dir = "build/tex"
```

## Commands

| | |
| --- | --- |
| `build` | Run the build command, or `rojo build`. |
| `check [paths]` | luau-lsp with a Rojo sourcemap and Roblox's global types. |
| `save [-t test]` | Upload the build as a saved version. Players are not affected. |
| `e2e [mode] [-t test]` | Run the harness in the saved version. Exits 1 unless it passes. |
| `run file.luau` | Run any Luau in the saved place's server and print the log (`-` reads stdin). |
| `publish` | Make the build live, only if this exact build passed e2e. |
| `ship` | Build, check, save (to `[test]` if there is one), e2e, then publish to `[live]`. |
| `upload [group]` | Upload changed asset files. Ids go to `assets/lock.json`. |
| `status` | What is built, saved, tested and published. |
| `doctor` | Check tools, keys and access. |
| `mcp` | Serve the tools over MCP (stdio). |

## How the e2e harness works

`rbxship e2e` writes `build/e2e_bundle.luau`:

```lua
local RBXSHIP = { server = { ... }, remotes = { ... } }   -- only if the harness mentions RBXSHIP
local SRC = {}
SRC['Config'] = function(script, game, require) ... end    -- every module, wrapped
...
<your harness>
```

The harness loads `ServerMain` and `ClientMain` through its own `require`. Each side gets a `game` whose `Players`, `UserInputService`, `RunService`, `DataStoreService` and `ReplicatedStorage` are fakes, and the rest of the DataModel is real. Remote events are joined back to back with a short delay, so the server and client halves talk to each other as they would over the network. The template's prelude does all of this. You write the test section at the bottom.

The harness runs in a server, so there is no rendering: no camera picture and no pixel tests. Everything the game computes is real, including what the UI builds.

## In CI

```yaml
- run: pipx install git+https://github.com/kingbaldwin11/rbxship
- run: rbxship ship --no-publish -t test
  env:
    RBXSHIP_TEST_API_KEY: ${{ secrets.RBXSHIP_TEST_API_KEY }}
    RBXSHIP_NO_PUBLISH: "1"
```

## License

MIT
