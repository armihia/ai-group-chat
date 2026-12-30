"""只在独立进程里调用官方 OpenViking。所有内容来自本轮获准使用的候选，不初始化存储或模型。"""

from __future__ import annotations

import json
import sys
from importlib.metadata import version
from pathlib import Path


def main() -> None:
    runtime = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(runtime))
    output = sys.stdout
    sys.stdout = sys.stderr

    from openviking.retrieve.context_assembler.budget import plan_entries
    from openviking.retrieve.context_assembler.gather import Candidate

    def send(value: dict) -> None:
        output.buffer.write((json.dumps(value, separators=(",", ":")) + "\n").encode())
        output.buffer.flush()

    send({"version": version("openviking")})
    for line in sys.stdin.buffer:
        request = json.loads(line)
        contents = {}
        candidates = []
        mapping = {}
        for index, source in enumerate(request["sources"]):
            uri = f"viking://user/memories/events/{source['id']}.md"
            mapping[uri] = index
            score = source["score"]
            candidates.append(
                Candidate(
                    uri=uri,
                    base_uri=uri,
                    category="events",
                    score=score,
                    ranked_score=score,
                    level=2,
                    abstract=source["abstract"],
                    origin="direct",
                    is_directory=False,
                    read_ctx=None,
                )
            )
            contents[uri] = "# Summary\n" + source["overview"] + "\n\n# 原文\n" + source["full"]
        plan = plan_entries(candidates, contents, max_tokens=request["budget"])
        send({"entries": [[mapping[e.uri], e.detail] for e in plan.entries], "stats": plan.stats})


if __name__ == "__main__":
    main()
