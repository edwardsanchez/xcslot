# Xcode MCP bridge experiment

The prefix launches Apple's stdio MCP server. It forwards requests to that server and routes a single explicit plain `BuildProject` on the selected worktree through a private xcslot slot. The slot's build also uses Apple MCP. The proxy reads scheme and destination from the original workspace. It holds the slot through build and close, keeps IDE writes inside the slot, and sends requests with changed file membership or project definitions to Apple MCP on the original worktree. Build results retain Apple's MCP shape and its full-log path.

This is a benchmark harness for an already enabled headless Xcode service, one Xcode project, one warm slot, and serial builds. Test calls and other tools pass through to Apple. Cancellation, complete log-tool routing, and crash recovery need further work. An uncertain slot workspace is marked for cleanup and bypassed on later requests.

## Reproduce

Build xcslot in this checkout with Bun 1.4.5. Use the built binary directly. The experiment uses a private absolute path for its app worktrees and slot data.

```sh
bun install --frozen-lockfile
bun scripts/build.ts --target host
export XCSLOT_MCP_BIN="$PWD/dist/xcslot"
export XCSLOT_MCP_BENCH_ROOT="$(mktemp -d)"
git clone https://github.com/Dimillian/IceCubesApp.git "$XCSLOT_MCP_BENCH_ROOT/ice"
git -C "$XCSLOT_MCP_BENCH_ROOT/ice" checkout --detach 9efcb16e720f337a401cf61c8e300dd043368282
cat > "$XCSLOT_MCP_BENCH_ROOT/ice/IceCubesApp.xcconfig" <<'CONFIG'
BUNDLE_ID_PREFIX = org.example.xcslotbenchmark
CODE_SIGNING_ALLOWED = NO
COMPILER_INDEX_STORE_ENABLE = NO
ONLY_ACTIVE_ARCH = YES
CONFIG
printf '%s\n' '{"slots":1,"maxConcurrent":1,"waitSeconds":0}' > "$XCSLOT_MCP_BENCH_ROOT/slot-config.json"
(
  cd "$XCSLOT_MCP_BENCH_ROOT/ice"
  xcodebuild -resolvePackageDependencies -project IceCubesApp.xcodeproj -scheme IceCubesApp -derivedDataPath ../seed-dd
)
cd experiments/mcpbridge
python3 bench.py direct direct-a cold warm1 warm2 warm3
python3 bench.py wrapped wrapped-a cold warm1 warm2 warm3
python3 bench.py wrapped wrapped-b fresh
python3 bench.py direct direct-b fresh
python3 bench.py wrapped wrapped-c fresh
python3 bench.py wrapped wrapped-d fresh
python3 verify_probe.py
python3 controls.py
python3 bench.py wrapped wrapped-b recovery
```

The harness times the tool request through response with a monotonic clock. Client startup, original workspace opening and package downloads are outside the measured window. Opening, syncing and closing the slot workspace are inside the wrapper's measured window. SwiftPM checkout data is copied into independent DerivedData folders before cold compilation. No simulator launch is required. Results and local Apple build logs appear under `XCSLOT_MCP_BENCH_ROOT`.

With the fixture and dependency seed prepared, the experimental stdio prefix is:

```sh
python3 /absolute/path/to/proxy.py /absolute/path/to/IceCubesApp.xcodeproj xcrun mcpbridge
```

Launch it from the worktree containing the project. A client should open that project's absolute path, select a scheme and destination with Apple's tools, and supply the returned workspace identifier on `BuildProject`.
