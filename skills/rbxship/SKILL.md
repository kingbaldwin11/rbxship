---
name: rbxship
description: Build, test and publish a Roblox game from the command line with rbxship, without Roblox Studio. Use in any project with an rbxship.toml, or when asked to save, test, e2e-test, publish, ship or upload assets for a Roblox place, or to run Luau inside a place.
---

# Shipping a Roblox place with rbxship

rbxship drives Roblox Open Cloud. It never needs Studio, which also means it runs on Linux and in CI. The project's `rbxship.toml` names the place, the build command and the e2e harness. Use the `rbxship` MCP tools, or the CLI (`rbxship <command>`, or `python3 -m rbxship <command>`).

## The order that matters

1. `build`: build the place file (the project's own build command, or `rojo build`).
2. `check`: type-check with luau-lsp. Fix type errors before going further.
3. `save`: upload the build as a **saved** version. Nobody plays it, and players are not affected.
4. `e2e`: run the project's harness inside that saved version on Roblox's servers. Client and server modules run together in one real engine, with the player and input faked. It passes only when the task completes, prints the pass line, and prints no fail line.
5. `publish`: make that build live. rbxship refuses unless this exact build passed e2e.

`ship` runs all five in order and stops at the first failure. When the project has a `[test]` target, `ship` saves and tests against that private copy and publishes only to `[live]`.

## Rules

- Never publish a build that has not passed e2e. Never pass `--force` to publish unless the person asked for exactly that.
- After changing any source file, build, save and e2e again before publishing. A pass belongs to one build.
- In a cloud or CI session, use `--target test` (or `RBXSHIP_TARGET=test`), and leave publishing to a person (`RBXSHIP_NO_PUBLISH=1` enforces that). Open a pull request with the e2e output instead.
- `run` executes Luau in the saved place's server. Use it to inspect the DataModel or to try out engine behaviour. It cannot see a real client.
- HTTP 401 means the key is wrong or revoked: ask the person for a new one, and never print a key. HTTP 403 means the key lacks a scope (it needs universe-places write and luau-execution-sessions write), or the place is not on its allow list.
- Asset uploads are content-hashed into the lock file (`assets/lock.json` by default). Commit that file, so nothing is uploaded twice.

## Writing or extending the e2e harness

`rbxship init` writes `test/e2e.luau`, a prelude plus an empty test section. rbxship injects the game's modules in front of it as `SRC[name]`, along with `RBXSHIP.server` (the server module names) and `RBXSHIP.remotes` (read from the Net module's `EVENTS` and `FUNCS` tables). In the test section, use `main`, `load`, `tap`, `hold`, `press`, `release`, `button`, `look`, `waitFor`, `check` and `say`. End with the `E2E PASS` / `E2E FAIL` line. The timeout (default 280 s) caps the whole run, so keep waits short.
