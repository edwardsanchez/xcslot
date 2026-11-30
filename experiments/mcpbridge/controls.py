"""Positive and negative controls for the warmed slot, over Apple's actual MCP."""
from bench import build, setup

work = setup("wrapped-edited")
source = work / "IceCubesApp/App/Main/AppView.swift"
original = source.read_bytes()
marker = "XcslotPrototypeExistingSourceProbe"
try:
    source.write_bytes(f'#error("{marker}")\n'.encode() + original)
    build("wrapped-edited", "wrapped", ["content-error"], expected=marker)
finally:
    source.write_bytes(original)

work = setup("wrapped-invalid")
added = work / "IceCubesApp/App/Main/XcslotPrototypeInvalid.swift"
marker = "XcslotPrototypeNewSourceProbe"
try:
    added.write_text(f'#error("{marker}")\n')
    build("wrapped-invalid", "wrapped", ["membership-error"], expected=marker)
finally:
    added.unlink()
