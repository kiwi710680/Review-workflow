"""離線後端：不呼叫任何模型，依 JSON schema 產生格式正確的假結果，只用來測試流程與報告版面。

引用欄位（quote）會從計畫書原文挑句子，讓引用核對能正常運作；分數與評語沒有意義。
"""
from __future__ import annotations

import hashlib
import random

QUOTE_KEYS = {"quote"}


class OfflineBackend:
    name = "offline"
    model = None

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 0) -> tuple[dict, dict]:
        meta = meta or {}
        seed = int(hashlib.sha256((meta.get("stage", "") + meta.get("persona", "") +
                                   meta.get("proposal_id", "")).encode()).hexdigest(), 16)
        rng = random.Random(seed)
        sentences = meta.get("sentences") or ["（無法擷取原文）"]
        return fake(schema, rng, sentences, key=""), {"offline": True}


def fake(schema: dict, rng: random.Random, sentences: list[str], key: str):
    t = schema.get("type")
    if "enum" in schema:
        return rng.choice(schema["enum"])
    if t == "object":
        return {k: fake(sub, rng, sentences, k) for k, sub in schema.get("properties", {}).items()}
    if t == "array":
        item = schema["items"]
        # 有 enum id 的陣列（例如細項）：每個 id 各一筆，維持完整
        idp = item.get("properties", {}).get("id") or item.get("properties", {}).get("no")
        if item.get("type") == "object" and idp and "enum" in idp:
            out = []
            for v in idp["enum"]:
                o = fake(item, rng, sentences, key)
                o["id" if "id" in item["properties"] else "no"] = v
                out.append(o)
            return out
        n = 3 if key in ("strengths", "weaknesses", "keep") else rng.randint(1, 3)
        return [fake(item, rng, sentences, key) for _ in range(n)]
    if t == "integer":
        return rng.randint(1, 5)
    if t == "number":
        return round(rng.uniform(0, 10), 1)
    if t == "boolean":
        return rng.random() < 0.5
    if key in QUOTE_KEYS:
        return rng.choice(sentences)
    return f"（離線測試：{key or '文字'}）"
