"""LLM 後端。

- ClaudeBackend：呼叫 Anthropic API（需要 `pip install anthropic` 與 API 金鑰）。
- OfflineBackend：不連網，用程式檢查結果產生「假審查」，只用來測試流程與報告版面；分數沒有意義。

兩者都實作 complete_json(system, content, schema, meta) -> (dict, usage)。
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import random
from typing import Any

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
MAX_IMAGE_SIDE = 1568
MAX_IMAGES = 8


# ---------------------------------------------------------------- 內容區塊
def proposal_blocks(proposal, pi_text: str | None, include_images: bool = True,
                    similar_text: str = "") -> list[dict]:
    """計畫書內容（會被每位審查者重複使用，最後一塊加 cache_control 讓後續呼叫讀快取）。"""
    blocks: list[dict] = [{
        "type": "text",
        "text": "以下是待審的計畫書全文（[第 N 頁] 為頁碼標記）：\n\n" + proposal.text_with_page_markers(),
    }]
    if include_images and proposal.figures:
        # 點陣圖依面積排序在前（與 v1.1.0 相同），向量圖裁切排在後面，不會擠掉原本會送出的圖
        figs = sorted(proposal.figures, key=lambda f: (getattr(f, "vector", False), -f.width * f.height))[:MAX_IMAGES]
        for i, fig in enumerate(figs, 1):
            where = f"第 {fig.page} 頁" if fig.page else "頁碼未知"
            blocks.append({"type": "text", "text": f"計畫書中的圖 {i}（{where}）："})
            blocks.append(_image_block(fig.image))
    if pi_text:
        blocks.append({"type": "text", "text": "主持人近五年研究表現資料（由申請人提供）：\n\n" + pi_text})
    if similar_text:
        blocks.append({"type": "text", "text": similar_text})
    blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


def _image_block(img) -> dict:
    img = img.copy()
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode("ascii")}}


# ---------------------------------------------------------------- Claude
class ClaudeBackend:
    name = "claude"

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT):
        try:
            import anthropic
        except ImportError as e:
            raise SystemExit("找不到 anthropic 套件。請先執行：pip install anthropic") from e
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 32000) -> tuple[dict, dict]:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": (meta or {}).get("effort") or self.effort,
                           "format": {"type": "json_schema", "schema": schema}},
        )
        msg = self._stream(kwargs)
        if msg.stop_reason == "refusal":
            raise RuntimeError(f"模型拒絕回應：{getattr(msg, 'stop_details', None)}")
        if msg.stop_reason == "max_tokens":
            raise RuntimeError("回應超過 max_tokens 被截斷；請調高 max_tokens 或降低 effort。")
        # 中途發生 fallback 時，被拒絕模型的半段文字會留在 fallback 區塊之前；只取最後一個 fallback 之後的文字。
        blocks = list(msg.content)
        last_fb = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)
        texts = [b.text for b in blocks[last_fb + 1:] if b.type == "text"]
        text = texts[-1] if texts else ""
        usage = {
            "input_tokens": msg.usage.input_tokens,
            "output_tokens": msg.usage.output_tokens,
            "cache_read_input_tokens": getattr(msg.usage, "cache_read_input_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(msg.usage, "cache_creation_input_tokens", 0) or 0,
            "model": msg.model,
        }
        return json.loads(text), usage

    def _stream(self, kwargs: dict):
        # 預設開啟 server-side fallback：被安全分類器拒絕時由 API 自動改用其他模型重跑。
        # 若帳號或 SDK 版本不支援，退回一般請求。
        try:
            with self.client.beta.messages.stream(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            ) as stream:
                return stream.get_final_message()
        except (TypeError, self.anthropic.BadRequestError) as e:
            if isinstance(e, self.anthropic.BadRequestError) and "fallback" not in str(e).lower():
                raise
        with self.client.messages.stream(**kwargs) as stream:
            return stream.get_final_message()


