# IceCubesApp benchmark for an xcslot MCP prefix

Both routes use Apple's headless Xcode MCP. The experimental stdio prefix routes a plain, explicitly scoped `BuildProject` request to a warm slot. File tools keep the original workspace. Each slot is locked through the build and workspace close. A changed file set or project definition sends the request to Apple MCP on the real worktree.

## Results

IceCubesApp commit `9efcb16e720f337a401cf61c8e300dd043368282`, scheme `IceCubesApp`, and the generic iOS Simulator destination. Apple M6 with 24 GB RAM, macOS 27.0.1, Xcode 27.2 (27B52). Both methods used all 18 pinned remote package revisions, with checkout data copied before compilation.

| Build                                              | Direct Apple MCP | xcslot prefix and Apple MCP |
| -------------------------------------------------- | ---------------: | --------------------------: |
| First build, empty build products                  |  117.8 s (1 run) |             124.6 s (1 run) |
| Unchanged rebuild in the same worktree             | 3.2 s median (3) |           18.8 s median (3) |
| First build in another worktree at the same commit |  111.5 s (1 run) |           23.8 s median (3) |

New worktrees through the warm slot took 17.3, 23.8, and 27.2 seconds. The direct build and the wrapped median differ by 87.6 seconds, or about 4.7× on this machine. All three wrapped handoffs succeeded with zero Swift per-file compile entries in Apple's returned logs. The slot also produced an arm64 and x86_64 simulator app.

Same-worktree times were 17.8, 3.2, and 2.3 seconds direct, and 24.3, 18.8, and 16.4 seconds wrapped. The prototype's slot open and close path is expensive on already warm worktrees. The measurements are tool request to response, including the wrapper's slot sync, opening, and closing when used. Original MCP session startup, worktree creation, original workspace opening, and dependency acquisition are outside the timed region. The first empty-slot wrapper call includes cloning its SwiftPM seed. Builds ran on a shared machine, with one timed cold observation per route and a single direct sample in a second worktree.

## Reproduction and evidence

The local raw observations are in `results.jsonl`. Each row names its copied Apple build log under `evidence/`. The experimental checkout contains the stdio prefix, benchmark driver, and fixture setup.

## Correctness checks

- Apple MCP file discovery, write, and read reached the original worktree. The matching slot file stayed byte-for-byte identical. The fixture edit was restored.
- A deliberate compiler error in an existing file failed the build inside the slot. A newly added Swift file sent the build to the original worktree through Apple MCP, where the compiler reported the added file's error. The warm slot built successfully again after returning to the original file set.
- All experiment workspaces were closed. The dedicated slot root and the checked-out source are local to this experiment.
- xcslot formatting, types, reference tables, and 46 fast tests passed. The native xcslot end-to-end test passed. The prototype exercised BuildProject, with test tools forwarded to Apple on the original workspace. Warm-slot test routing and cancellation behavior remain unverified.
