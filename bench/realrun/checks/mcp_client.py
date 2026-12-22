"""A minimal client for a computer-use binary, for checks that run inside the desktop container."""
import json
import subprocess


class Client:
    def __init__(self, binary):
        self.calls = 0
        self.process = subprocess.Popen([binary, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True)
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "check", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def request(self, method, params):
        self.calls += 1
        self.send({"jsonrpc": "2.0", "id": self.calls, "method": method, "params": params})
        while True:
            reply = json.loads(self.process.stdout.readline())
            if reply.get("id") == self.calls:
                return reply["result"]

    def tool(self, name, **arguments):
        """Call AX or GUI and return the text of the result."""
        content = self.request("tools/call", {"name": name, "arguments": arguments})["content"]
        return "\n".join(item["text"] for item in content if item["type"] == "text")

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=20)
