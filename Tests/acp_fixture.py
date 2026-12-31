"""Tiny ACP fixture for the offline integration tests."""

import json
import os
import sys


def send(**message):
    print(json.dumps(dict(jsonrpc="2.0", **message)), flush=True)


def main():
    assert not any(k in os.environ for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"))
    assert not os.listdir(".")
    nonce = "local"
    mode = None
    for raw in sys.stdin:
        packet = json.loads(raw)
        method, seq = packet.get("method"), packet.get("id")
        if not method:
            continue
        params = packet["params"]
        if method == "initialize":
            assert not params["clientCapabilities"]["terminal"]
            result = {"protocolVersion": 1, "agentInfo": {"name": "Fixture", "version": "1.0"}}
        elif method == "session/new":
            assert not params["mcpServers"]
            result = {"sessionId": nonce, "modes": {"availableModes": [{"id": "plan"}]}}
        elif method == "session/set_mode":
            mode = params["modeId"]
            result = {}
        elif method == "session/prompt":
            assert mode == "plan" and params["sessionId"] == nonce
            send(id=701, method="session/request_permission", params={"sessionId": nonce})
            denied = json.loads(sys.stdin.readline())
            assert denied["result"]["outcome"]["outcome"] == "cancelled"
            send(id=702, method="fs/read_text_file", params={"path": "/unused"})
            assert json.loads(sys.stdin.readline())["error"]["code"] == -32601
            for sid, role, value in (
                (nonce, "agent_thought_chunk", "hidden"),
                ("other", "agent_message_chunk", "wrong task"),
                (nonce, "agent_message_chunk", "测试通过"),
            ):
                send(
                    method="session/update",
                    params={
                        "sessionId": sid,
                        "update": {
                            "sessionUpdate": role,
                            "content": {"type": "text", "text": value},
                        },
                    },
                )
            result = {"stopReason": "end_turn"}
        else:
            result = {}
        send(id=seq, result=result)


if __name__ == "__main__":
    main()
