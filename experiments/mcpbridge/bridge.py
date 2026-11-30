"""Small stdio client used by the experiment and its benchmark driver."""
import contextlib
import json
import os
from pathlib import Path
import plistlib
import pwd
import select
import subprocess
import time
from urllib.parse import unquote


def launcher():
    return Path(subprocess.check_output(["xcrun", "--find", "mcp-server"], text=True).strip())


def environment():
    developer = launcher().parents[2]
    service = developer / "Library/Xcode/Agents/Xcode Service.app/Contents/MacOS/Xcode Service"
    entries = subprocess.check_output(["ps", "-axo", "pid=,comm="], text=True).splitlines()
    pids = [row.split(None, 1)[0] for row in entries if row.strip().endswith(str(service))]
    if len(pids) != 1:
        raise RuntimeError("Expected one headless Xcode service for the selected Xcode")
    return {**os.environ, "DEVELOPER_DIR": str(developer), "MCP_XCODE_PID": pids[0]}


class Client:
    def __init__(self, command=("xcrun", "mcpbridge"), env=None, cwd=None):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        bufsize=0, env=env or environment(), cwd=cwd)
        self.buffer = b""
        self.sequence = 0

    def send(self, message):
        self.process.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())

    def receive(self, deadline):
        while b"\n" not in self.buffer:
            if not select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                raise TimeoutError("MCP response timed out")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError("MCP transport ended")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def request(self, method, params, timeout=40):
        self.sequence += 1
        self.send(dict(method=method, params=params, id=self.sequence))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            msg = self.receive(deadline)
            if msg.get("id") == self.sequence and "method" not in msg:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg["result"]
        raise TimeoutError(method)

    def initialize(self):
        self.request("initialize", dict(protocolVersion="2025-03-26", capabilities={},
                                         clientInfo={"name":"xcslot-mcp-prototype", "version":"0.1"}))
        self.send(dict(method="notifications/initialized"))

    def tool(self, name, **args):
        return self.request("tools/call", dict(name=name, arguments=args),
                            timeout=900 if name == "BuildProject" else 40)

    def stop(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)


@contextlib.contextmanager
def client(*args, **kw):
    c = Client(*args, **kw)
    try:
        c.initialize()
        yield c
    finally:
        c.stop()


def value(result):
    if result.get("isError"):
        raise RuntimeError(result.get("content"))
    if "structuredContent" in result:
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])


def workspace_path(result):
    return Path(unquote(result["workspacePath"])).resolve()


def open_project(c, project):
    info = value(c.tool("XcodeOpenWorkspace", path=str(project)))
    if workspace_path(info) != project:
        raise RuntimeError("Xcode opened a different workspace")
    return info["workspaceIdentifier"]


def select_build(c, target, scheme, platform="com.apple.platform.iphonesimulator", title=None):
    info = value(c.tool("XcodeSwitchScheme", workspaceIdentifier=target, schemeName=scheme))
    if info["activeSchemeName"] != scheme:
        raise RuntimeError("Xcode selected a different scheme")
    choices = value(c.tool("XcodeListRunDestinations", workspaceIdentifier=target))["destinations"]
    matches = [d for d in choices if d["displayTitle"] == title] if title else [
        d for d in choices if d.get("isGenericDevice") and d.get("platformIdentifier") == platform]
    dest, = matches
    chosen = value(c.tool("XcodeSwitchRunDestination", workspaceIdentifier=target,
                          displayTitle=dest["displayTitle"]))
    if chosen["activeDestinationDisplayTitle"] != dest["displayTitle"]:
        raise RuntimeError("Xcode selected a different destination")
    return dest["displayTitle"]


@contextlib.contextmanager
def isolated_data(project, data):
    user = pwd.getpwuid(os.getuid()).pw_name
    settings = project / "project.xcworkspace/xcuserdata" / (user+".xcuserdatad") / "WorkspaceSettings.xcsettings"
    if not settings.resolve().is_relative_to(project):
        raise ValueError("Workspace settings escaped project")
    settings.parent.mkdir(parents=True, exist_ok=True)
    before = settings.read_bytes() if settings.exists() else None
    prefs = plistlib.loads(before) if before else {}
    prefs.update(DerivedDataLocationStyle="AbsolutePath", DerivedDataCustomLocation=str(data))
    settings.write_bytes(plistlib.dumps(prefs))
    try:
        yield
    finally:
        if before is None:
            settings.unlink(missing_ok=True)
        else:
            settings.write_bytes(before)


def derived_name(project):
    import hashlib
    digest = hashlib.md5(str(project).encode()).digest()
    def letters(chunk):
        n = int.from_bytes(chunk, "big")
        chars = []
        for _ in range(14):
            n, i = divmod(n, 26)
            chars.append(chr(ord("a")+i))
        return "".join(reversed(chars))
    return project.stem + "-" + letters(digest[:8]) + letters(digest[8:])
