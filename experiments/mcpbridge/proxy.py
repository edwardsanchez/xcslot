"""Experimental prefix over Apple's bridge. Only explicit BuildProject requests are redirected."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from urllib.parse import unquote

from bench import ROOT, seed
from bridge import client, environment, isolated_data, open_project, value, workspace_path

SLOTS = ROOT / "prototype-slots"
XCSLOT = Path(os.environ.get("XCSLOT_MCP_BIN", ROOT / "xcslot/dist/xcslot")).resolve()
TOOL = "BuildProject"


def fingerprint(workspace):
    paths = subprocess.check_output(["git","ls-files","-co","--exclude-standard","-z"])
    digest = hashlib.sha256(os.fsencode(workspace))
    for name in sorted(set(paths.split(b"\0")) - {b""}):
        path = Path(os.fsdecode(name))
        if not path.is_file():
            continue
        digest.update(name+b"\0")
        if path.name in ("project.pbxproj","contents.xcworkspacedata","Package.swift","Package.resolved") or path.suffix in (".xcconfig",".xcscheme"):
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def worker(relative, original, arguments, output_path):
    workspace = (Path.cwd() / relative).resolve(strict=True)
    if not workspace.is_relative_to(Path.cwd()) or workspace.suffix != ".xcodeproj":
        raise ValueError("The experiment needs a project within the mirrored checkout")
    data = Path(os.environ["XCSLOT_DERIVED_DATA"])
    receipt = data.parent / "mcp-membership"
    sig = fingerprint(relative)
    if receipt.exists() and receipt.read_text() != sig:
        output_path.write_text(json.dumps({"fallback":"slot source membership changed"}))
        return
    receipt.write_text(sig)
    seed(workspace,data)
    with client() as c:
        choices = value(c.tool("XcodeListRunDestinations", workspaceIdentifier=original))
        scheme, title = choices["activeSchemeName"], choices["activeDestinationDisplayTitle"]
        if not scheme or not title:
            output_path.write_text(json.dumps({"fallback":"original workspace has no active scheme or destination"}))
            return
        active = SLOTS / "workspace-in-use"
        active.write_text(str(workspace))
        with isolated_data(workspace,data):
            target = open_project(c,workspace)
            try:
                selected = value(c.tool("XcodeSwitchScheme",workspaceIdentifier=target,schemeName=scheme))
                if selected["activeSchemeName"] != scheme:
                    raise RuntimeError("Scheme did not round-trip")
                chosen = value(c.tool("XcodeSwitchRunDestination",workspaceIdentifier=target,displayTitle=title))
                if chosen["activeDestinationDisplayTitle"] != title:
                    raise RuntimeError("Destination did not round-trip")
                result = c.tool(TOOL, **{**arguments,"workspaceIdentifier": target})
            finally:
                value(c.tool("XcodeCloseWorkspace",workspaceIdentifier=target))
        active.unlink()
        # Rebase source paths in diagnostics while keeping Xcode's actual log path and result shape.
        worktree = Path(os.environ["XCSLOT_WORKTREE"])
        mapped = json.dumps(result).replace(str(Path.cwd()),str(worktree))
        output_path.write_text(json.dumps({"result":json.loads(mapped),"workspace":str(workspace)}))


def note(message, **fields):
    print(json.dumps(dict(message=message, **fields)), file=sys.stderr, flush=True)


def build_in_slot(project, original, arguments):
    SLOTS.mkdir(exist_ok=True)
    root = Path(subprocess.check_output(["git","rev-parse","--show-toplevel"],text=True).strip()).resolve()
    relative = str(project.relative_to(root))
    with (SLOTS/"prototype.lock").open("a") as lock, tempfile.TemporaryDirectory(dir=SLOTS) as tmp:
        # The benchmark has a dedicated slot namespace. Serializing at the prefix also
        # keeps a slot quarantined if Apple leaves it open after cancellation or failure.
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (SLOTS/"workspace-in-use").exists():
            return {"fallback":"the previous slot workspace needs cleanup"}
        result = Path(tmp)/"result.json"
        env = {**os.environ,"XCSLOT_HOME":str(SLOTS/"slots"),"XCSLOT_CONFIG":str(ROOT/"slot-config.json")}
        cmd=[XCSLOT,"run","--no-write-back","--no-wait","--from",root,"--",
             sys.executable,Path(__file__).resolve(),"--worker",relative,original,json.dumps(arguments),result]
        done=subprocess.run(cmd,env=env,stdin=subprocess.DEVNULL,stdout=sys.stderr,stderr=sys.stderr)
        if done.returncode or not result.is_file():
            raise RuntimeError("The slotted Xcode request did not complete")
        return json.loads(result.read_text())


def proxy(project, command):
    apple = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=environment())
    opened = None
    pending_opens = set()
    outgoing = threading.Lock()
    incoming = threading.Lock()
    worker_thread = None

    def send_to_apple(line):
        with outgoing:
            apple.stdin.write(line)
            apple.stdin.flush()

    def send_to_client(line):
        with incoming:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()

    def relay():
        nonlocal opened
        for line in apple.stdout:
            try:
                reply = json.loads(line)
                identifier = reply.get("id")
                if identifier in pending_opens and "method" not in reply:
                    pending_opens.discard(identifier)
                    info = value(reply["result"])
                    if workspace_path(info) == project:
                        opened = info["workspaceIdentifier"]
            except (KeyError, ValueError, RuntimeError, TypeError):
                pass
            send_to_client(line)

    def route(line, identifier, arguments, original):
        try:
            response = build_in_slot(project,original,arguments)
            if "fallback" in response:
                note("direct Apple MCP",reason=response["fallback"],id=identifier)
                send_to_apple(line)
                return
            note("warm-slot Apple MCP",workspace=response["workspace"],id=identifier)
            result=dict(jsonrpc="2.0",id=identifier,result=response["result"])
        except Exception as exc:
            # Once sent, a build with an uncertain outcome is never retried.
            result=dict(jsonrpc="2.0",id=identifier,error=dict(code=-32000,message=str(exc)))
        send_to_client((json.dumps(result)+"\n").encode())

    relay_thread=threading.Thread(target=relay,daemon=True)
    relay_thread.start()
    try:
        for line in sys.stdin.buffer:
            try:
                req=json.loads(line)
                call=req.get("params",{}) if req.get("method")=="tools/call" else {}
                arguments=call.get("arguments",{})
                identifier=req.get("id")
                target=arguments.get("workspaceIdentifier")
                if call.get("name") == "XcodeOpenWorkspace" and identifier is not None:
                    if Path(unquote(arguments.get("path",""))).resolve()==project:
                        pending_opens.add(identifier)
                available = worker_thread is None or not worker_thread.is_alive()
                if call.get("name")==TOOL and identifier is not None and opened and available and target in (opened,str(project)) and not arguments.get("buildForTesting"):
                    worker_thread=threading.Thread(target=route,args=(line,identifier,arguments,opened))
                    worker_thread.start()
                    continue
            except (ValueError, TypeError, AttributeError):
                pass
            send_to_apple(line)
    finally:
        if worker_thread is not None:
            worker_thread.join()
        apple.stdin.close()
        relay_thread.join(timeout=5)
        if apple.poll() is None:
            apple.terminate()
        apple.wait()


if __name__=="__main__":
    if sys.argv[1]=="--worker":
        worker(sys.argv[2],sys.argv[3],json.loads(sys.argv[4]),Path(sys.argv[5]))
    else:
        proxy(Path(sys.argv[1]).resolve(),sys.argv[2:] or ["xcrun","mcpbridge"])
