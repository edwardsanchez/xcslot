from pathlib import Path
import json
import sys

from bench import SCRIPTS, PROJECT, setup
from bridge import client, open_project, value
from proxy import SLOTS


def file_tools():
    work = setup("wrapped-b")
    project = work / PROJECT
    src = work / "IceCubesApp/App/Main/AppView.swift"
    slot = next((SLOTS/"slots").glob("*/1/src/IceCubesApp/App/Main/AppView.swift"))
    original = src.read_text()
    slot_bytes = slot.read_bytes()
    marker = "// xcslot-prototype-file-tool-check"
    with client([sys.executable,str(SCRIPTS/"proxy.py"),str(project)],cwd=work) as c:
        target = open_project(c,project)
        try:
            listing = value(c.tool("XcodeGlob",pattern="**/AppView.swift", workspaceIdentifier=target))
            print(json.dumps(listing),flush=True)
            match, = [p for p in listing.get("matches",[]) if isinstance(p,str) and p.endswith("/App/Main/AppView.swift")]
            try:
                value(c.tool("XcodeWrite",filePath=match,content=marker+"\n"+original,workspaceIdentifier=target))
                result=value(c.tool("XcodeRead",filePath=match,workspaceIdentifier=target))
                assert marker in json.dumps(result) and marker in src.read_text()
                assert slot.read_bytes()==slot_bytes
            finally:
                if src.read_text()!=original:
                    src.write_text(original)
        finally:
            value(c.tool("XcodeCloseWorkspace",workspaceIdentifier=target))
    print("Apple MCP file write and read reached real worktree. Slot bytes unchanged.",flush=True)

if __name__=="__main__":
    file_tools()
