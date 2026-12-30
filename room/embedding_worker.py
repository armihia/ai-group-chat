"""多语编码子进程。仅从本机加载模型，通过标准输入输出收发文本和向量。"""

from __future__ import annotations

import base64
import importlib
import json
import sys
from pathlib import Path


def replies(lines, tokenize, encode):
    """同一时间只有一份后台资料。各批之间可直接回答前台查询，保留分词与原文位置。"""
    ranges, batches = [], []
    pos = size = 0
    for line in lines:
        request = json.loads(line)
        if isinstance(request, list):
            yield encode(*tokenize(*request))
            continue
        if request == "next":
            if not batches:
                yield {"restart": True}
                continue
        else:
            ranges, batches = tokenize(*request["index"])
            pos, size = 0, request["batch"]
        result = encode(ranges[pos : pos + size], batches[pos : pos + size])
        pos += size
        if pos < len(batches):
            result["more"] = True
        else:
            ranges, batches = [], []
        yield result


def main() -> None:
    # 推理库由独立的 Conda 环境提供，主服务无须加载它们。
    torch = importlib.import_module("torch")
    transformers = importlib.import_module("transformers")

    torch.set_num_threads(3)
    root = Path(sys.argv[1])
    model = (
        transformers.AutoModel.from_pretrained(
            root, local_files_only=True, trust_remote_code=False, use_safetensors=True
        )
        .cpu()
        .eval()
    )
    tokenizer = transformers.AutoTokenizer.from_pretrained(
        root, local_files_only=True, trust_remote_code=False
    )
    if not tokenizer.is_fast or model.config.hidden_size != 384:
        raise ValueError("需要带字符定位的多语 MiniLM 模型")

    def tokenize(title: str, body: str, passages: list[str] | None = None):
        ranges = []
        batches = []
        texts = [(False, p) for p in passages] if passages else [(True, title), (False, body)]
        for is_title, text in texts:
            if not text.strip():
                continue
            tokens = tokenizer(
                text, add_special_tokens=False, return_offsets_mapping=True, truncation=False, verbose=False
            )
            ids, offsets = tokens["input_ids"], tokens["offset_mapping"]
            for start in range(0, len(ids), 88):
                part = ids[start : start + 110]
                batches.append([tokenizer.cls_token_id, *part, tokenizer.sep_token_id])
                ranges.append(
                    [-1, -1] if is_title else [offsets[start][0], offsets[start + len(part) - 1][1]]
                )
                if passages:
                    break
        return ranges, batches

    def encode(ranges, batches) -> dict:
        vectors = bytearray()
        with torch.inference_mode():
            for pos in range(0, len(batches), 24):
                group = batches[pos : pos + 24]
                width = max(map(len, group))
                ids_tensor = torch.tensor(
                    [v + [tokenizer.pad_token_id] * (width - len(v)) for v in group], dtype=torch.long
                )
                mask = (ids_tensor != tokenizer.pad_token_id).long()
                output = model(input_ids=ids_tensor, attention_mask=mask).last_hidden_state
                pooled = (output * mask.unsqueeze(-1)).sum(1) / mask.sum(1, keepdim=True)
                vectors.extend(
                    torch.nn.functional.normalize(pooled, dim=1).numpy().astype("<f4", copy=False).tobytes()
                )
        return {"spans": ranges, "data": base64.b64encode(vectors).decode("ascii")}

    print('{"ready":true}', flush=True)
    for result in replies(sys.stdin.buffer, tokenize, encode):
        print(json.dumps(result, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
