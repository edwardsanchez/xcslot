"""Run serially against fresh worktrees of the same pinned revision."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from bridge import client, derived_name, isolated_data, open_project, select_build, value

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("XCSLOT_MCP_BENCH_ROOT", SCRIPTS)).resolve()
REPO = ROOT / "ice"
PROJECT = "IceCubesApp.xcodeproj"
SCHEME = "IceCubesApp"
SEED = ROOT / "seed-dd" / "SourcePackages"
ROWS = ROOT / "results.jsonl"

def seed(project, root):
    target = root / derived_name(project) / "SourcePackages"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp","-cR", SEED, target], check=True)
    state = target / "workspace-state.json"
    state.write_text(state.read_text().replace(str(SEED),str(target)))

def setup(name):
    work = ROOT / name
    if not work.exists():
        subprocess.run(["git","-C",REPO,"worktree","add","--detach",work,"HEAD"], check=True, stdout=subprocess.DEVNULL)
        shutil.copyfile(REPO/"IceCubesApp.xcconfig",work/"IceCubesApp.xcconfig")
    return work

def build(name, method, stages, expected=None):
    work = setup(name)
    project = work / PROJECT
    data = ROOT / ("base-"+name)
    seed(project, data)
    command = [sys.executable, str(SCRIPTS/"proxy.py"), str(project)] if method=="wrapped" else ["xcrun","mcpbridge"]
    with isolated_data(project,data), client(command,cwd=work) as c:
        target = open_project(c,project)
        try:
            dest = select_build(c,target,SCHEME)
            for stage in stages:
                start=time.monotonic()
                result = c.tool("BuildProject",workspaceIdentifier=target)
                elapsed=time.monotonic()-start
                info=value(result)
                logfile=info.get("fullLogPath")
                destination=ROOT / "evidence" / (name+"-"+stage+".log")
                destination.parent.mkdir(exist_ok=True)
                if logfile and Path(logfile).is_file():
                    shutil.copyfile(logfile,destination)
                log=destination.read_text(errors="replace") if destination.is_file() else ""
                ok=info.get("buildResult")=="The project built successfully."
                row=dict(method=method, worktree=name, stage=stage, seconds=round(elapsed,3),
                         success=ok, destination=dest, scheme=SCHEME, log=destination.name,
                         swiftPerFile=sum("builtin-SwiftPerFileCompile " in line for line in log.splitlines()),
                         xcodeSeconds=info.get("elapsedTime"))
                print(json.dumps(row),flush=True)
                with ROWS.open("a") as f:f.write(json.dumps(row)+"\n")
                if expected:
                    assert not ok and expected in (log+json.dumps(info)), info
                else:
                    assert ok, info
        finally:
            value(c.tool("XcodeCloseWorkspace",workspaceIdentifier=target))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("method",choices=["direct","wrapped"])
    p.add_argument("name")
    p.add_argument("stages",nargs="+")
    p.add_argument("--error")
    args=p.parse_args()
    build(args.name,args.method,args.stages,args.error)
