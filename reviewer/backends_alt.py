"""不需要付費 API 的後端。

- ClaudeCLIBackend：呼叫本機 Claude Code（`claude -p`），算在 Claude 訂閱額度內。
- CodexCLIBackend：呼叫本機 Codex（`codex exec`），算在 ChatGPT 訂閱額度內。
- GeminiCLIBackend：呼叫本機 Gemini CLI（`gemini -p`），需先安裝 Gemini CLI 並登入 Google 帳號。
- GeminiAPIBackend：Google Gemini API（可用免費額度），只用 Python 標準函式庫，需要 GEMINI_API_KEY。

全部實作 complete_json(system, content, schema, meta) -> (dict, usage)，與 llm.py 的後端相同介面。

資料使用：個人訂閱與免費 API 的條款各家不同，部分免費方案允許服務商用輸入改進產品。
送未公開的真實計畫書前，請先確認帳號的資料訓練設定與最新條款。
"""
from __future__ import annotations

import base64
import contextlib
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

CLI_TIMEOUT = 1200  # 秒；一次審查可能要好幾分鐘

DATA_NOTES = {
    "claude": "Anthropic API（付費）：依 API 商業條款，預設不拿輸入訓練模型。",
    "claude-cli": "Claude 訂閱（Claude Code）：個人方案的資料訓練設定依帳號而定，送真實計畫前請在 claude.ai 隱私設定確認。",
    "codex-cli": "ChatGPT 訂閱（Codex）：個人方案可能預設允許用對話改進模型，送真實計畫前請在 ChatGPT 資料控制設定確認。",
    "gemini-cli": "Gemini CLI（Google 帳號登入）：免費方案的資料條款可能允許 Google 使用輸入，請只用合成計畫書測試。",
    "gemini-api": "Gemini API 免費方案：條款通常允許 Google 用輸入改進產品，請只用合成計畫書測試。",
    "offline": "離線測試：計畫內容沒有送給任何模型；若開啟 PubMed 搜尋，計畫的英文關鍵詞會送到 NCBI。",
}


# ---------------------------------------------------------------- 共用工具
def flatten(system: str, content: list[dict], schema: dict, include_schema_text: bool,
            image_paths: list[str] | None = None) -> str:
    """把 API 格式的內容區塊攤平成一段文字提示。圖片改成檔案路徑說明。"""
    parts = []
    img_i = 0
    for b in content:
        if b["type"] == "text":
            parts.append(b["text"])
        elif b["type"] == "image":
            if image_paths and img_i < len(image_paths):
                parts.append(f"（此處的圖已存成檔案：{image_paths[img_i]}）")
            img_i += 1
    prompt = "\n\n".join(parts)
    if include_schema_text:
        prompt += ("\n\n輸出格式：只輸出一個 JSON 物件，不要加說明文字或 ``` 標記，"
                   "必須符合以下 JSON Schema：\n" + json.dumps(schema, ensure_ascii=False))
    return (system + "\n\n" + prompt) if system else prompt


def save_images(content: list[dict], folder: Path) -> list[str]:
    """圖存成 figure_N.png；檔案已存在且內容相同就不重寫（固定資料夾會被同時執行的委員共用）。"""
    paths = []
    for i, b in enumerate(x for x in content if x["type"] == "image"):
        p = folder / f"figure_{i + 1}.png"
        data = base64.standard_b64decode(b["source"]["data"])
        with _WORKDIR_LOCK:  # 同一程式的執行緒依序寫；別的程式正在讀時內容相同，留用舊檔
            if not (p.exists() and p.stat().st_size == len(data)):
                tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_bytes(data)
                try:
                    os.replace(tmp, p)
                except PermissionError:
                    tmp.unlink(missing_ok=True)
        paths.append(str(p))
    return paths


@contextlib.contextmanager
def stable_workdir(system: str, content: list[dict]):
    """依系統提示與圖的內容決定資料夾名稱：同一份計畫各步驟共用，不同計畫不會混用。
    資料夾內有計畫書的圖：超過 WORKDIR_KEEP_HOURS 沒用的資料夾會在下次執行時刪除。"""
    h = hashlib.sha256(system.encode("utf-8"))
    for b in content:
        if b["type"] == "image":
            h.update(b["source"]["data"].encode("ascii"))
    root = Path(tempfile.gettempdir()) / "nstc-review"
    d = root / h.hexdigest()[:16]
    _prune_workdirs(root, keep=d)
    d.mkdir(parents=True, exist_ok=True)
    os.utime(d)
    sys_file = d / "system.txt"
    with _WORKDIR_LOCK:  # 同一個程式裡同時執行的步驟（四位委員、新穎性＋架構圖）不要互相覆寫
        if not (sys_file.exists() and sys_file.read_text(encoding="utf-8") == system):
            tmp = d / f"system.{os.getpid()}.{threading.get_ident()}.tmp"
            tmp.write_text(system, encoding="utf-8")
            try:
                os.replace(tmp, sys_file)
            except PermissionError:  # 另一個程式正在讀：內容依雜湊相同，留用舊檔
                tmp.unlink(missing_ok=True)
    yield str(d)


_WORKDIR_LOCK = threading.Lock()
WORKDIR_KEEP_HOURS = 24


def _prune_workdirs(root: Path, keep: Path) -> None:
    if not root.exists():
        return
    cutoff = time.time() - WORKDIR_KEEP_HOURS * 3600
    for p in root.iterdir():
        try:
            if p.is_dir() and p != keep and p.stat().st_mtime < cutoff:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def extract_json(text: str) -> dict:
    """從模型輸出取出 JSON 物件（容許前後有說明文字或 ``` 標記）。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def conform(data, schema: dict, in_array: bool = False):
    """把不一定遵守 schema 的輸出整理成符合 schema 的形狀：
    補齊必填欄位、丟掉多餘欄位；陣列中 enum 欄位不合法或缺少的項目整筆剔除
    （例如不存在的評分項目 id，不能猜成別的項目）。最外層的 enum 不合法時用預設值。"""
    t = schema.get("type")
    if t == "object":
        data = data if isinstance(data, dict) else {}
        out = {}
        for k, sub in schema.get("properties", {}).items():
            if k in data:
                v = conform(data[k], sub)
                if v is not _INVALID:
                    out[k] = v
            if k not in out and k in schema.get("required", []):
                if in_array and "enum" in sub:
                    return _INVALID
                out[k] = _default(sub)
        return out
    if t == "array":
        items = data if isinstance(data, list) else []
        out = []
        for it in items:
            v = conform(it, schema["items"], in_array=True)
            if v is not _INVALID:
                out.append(v)
        return out
    if "enum" in schema:
        return data if data in schema["enum"] else _INVALID
    if t == "number":
        try:
            return float(data)
        except (TypeError, ValueError):
            return 0.0
    if t == "integer":
        try:
            return int(float(data))
        except (TypeError, ValueError):
            return 0
    if t == "boolean":
        return bool(data)
    return "" if data is None else str(data)


_INVALID = object()


def _default(schema: dict):
    t = schema.get("type")
    if "enum" in schema:
        # 模型漏填的判定不能用清單第一個值代替（會變成假的「推薦」「通過」）：
        # 有 na／unknown 就用它，否則留空（None），由後續流程標記為「未判定」
        for v in ("na", "unknown"):
            if v in schema["enum"]:
                return v
        return None
    return {"object": lambda: conform({}, schema), "array": list, "number": lambda: 0.0,
            "integer": lambda: 0, "boolean": lambda: False}.get(t, str)()


def _run(cmd: list[str], stdin_text: str, cwd: str, env: dict | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, input=stdin_text.encode("utf-8"), capture_output=True, cwd=cwd,
                          env=env, timeout=CLI_TIMEOUT)
    proc.stdout_text = proc.stdout.decode("utf-8", errors="replace")
    proc.stderr_text = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        tail = (proc.stderr_text or proc.stdout_text)[-1500:]
        raise RuntimeError(f"{Path(cmd[0]).name} 執行失敗（代碼 {proc.returncode}）：{tail}")
    return proc


# ---------------------------------------------------------------- Claude Code
class ClaudeCLIBackend:
    """`claude -p`：用 Claude 訂閱。以 --json-schema 取得結構化輸出，只開放 Read 工具讓它看圖。"""

    name = "claude-cli"

    def __init__(self, model: str | None = None, effort: str | None = None, exe: str | None = None):
        self.exe = exe or os.environ.get("GRADER_CLAUDE_PATH") or shutil.which("claude")
        if not self.exe:
            raise SystemExit("找不到 claude 指令。請先安裝 Claude Code 並登入。")
        self.model = model
        self.effort = effort

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 0) -> tuple[dict, dict]:
        effort = (meta or {}).get("effort") or self.effort
        # 固定工作資料夾：同一組圖與系統提示用同一個資料夾，讓各步驟的提示前段一致、較容易命中快取
        with stable_workdir(system, content) as tmp:
            imgs = save_images(content, Path(tmp))
            prompt = flatten("", content, schema, include_schema_text=False, image_paths=imgs)
            if imgs:
                # 文字刻意維持 v1.1.0 原樣（G1–G4 是舊代號）：這段會送給委員，改字就改了委員的輸入。
                # 1.1.1 試改成 5a–6c 沒有帶來好處，所以不改；要改請升版並用 compare 跟多次基準比較。
                prompt += "\n\n請用 Read 工具打開上述圖檔來檢查架構圖（圖的檢核點 G1–G4 需要看圖）。"
            sys_file = Path(tmp) / "system.txt"
            cmd = [self.exe, "-p", "--output-format", "json",
                   "--json-schema", json.dumps(schema, ensure_ascii=False),
                   "--system-prompt-file", str(sys_file),
                   # 只開 Read 工具看圖；工作目錄是暫存資料夾，-p 模式下讀取資料夾外的檔案會被拒絕
                   "--tools", "Read" if imgs else "",
                   "--no-session-persistence"]
            if self.model:
                cmd += ["--model", self.model]
            if effort:
                cmd += ["--effort", effort]
            env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}  # 允許在 Claude Code 裡呼叫
            t0 = time.time()
            proc = _run(cmd, prompt, cwd=tmp, env=env)
        out = json.loads(proc.stdout_text)
        if out.get("is_error"):
            raise RuntimeError(f"claude -p 回報錯誤：{out.get('result', '')[:500]}")
        data = out.get("structured_output")
        if data is None:
            data = extract_json(out.get("result", ""))
        usage = out.get("usage") or {}
        return conform(data, schema), {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens", 0),
            "seconds": round(time.time() - t0),
            "model": self.model or "claude-cli 預設模型",
        }


# ---------------------------------------------------------------- Codex
def find_codex() -> str | None:
    if os.environ.get("GRADER_CODEX_PATH"):
        return os.environ["GRADER_CODEX_PATH"]
    on_path = shutil.which("codex")
    if on_path:
        return on_path
    # Codex 桌面版內建的 CLI（資料夾名稱會隨版本變，取最新的）
    found = glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\OpenAI\Codex\bin\*\codex.exe"))
    return max(found, key=os.path.getmtime) if found else None


class CodexCLIBackend:
    """`codex exec`：用 ChatGPT 訂閱。以 --output-schema 取得結構化輸出，唯讀沙盒、不保存對話。"""

    name = "codex-cli"

    def __init__(self, model: str | None = None, effort: str | None = None, exe: str | None = None):
        self.exe = exe or find_codex()
        if not self.exe:
            raise SystemExit("找不到 codex。請安裝 Codex（或設定環境變數 GRADER_CODEX_PATH）並登入 ChatGPT。")
        self.model = model
        self.effort = effort

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 0) -> tuple[dict, dict]:
        with tempfile.TemporaryDirectory(prefix="grader_") as tmp:
            imgs = save_images(content, Path(tmp))
            prompt = flatten(system, content, schema, include_schema_text=False, image_paths=imgs)
            prompt += "\n\n只根據以上內容完成審查，不需要執行任何指令或讀取其他檔案。"
            schema_file = Path(tmp) / "schema.json"
            schema_file.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
            out_file = Path(tmp) / "last.txt"
            cmd = [self.exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
                   "--output-schema", str(schema_file), "-o", str(out_file)]
            for p in imgs:
                cmd += ["-i", p]
            if self.model:
                cmd += ["-m", self.model]
            effort = (meta or {}).get("effort") or self.effort
            if effort:
                cmd += ["-c", f'model_reasoning_effort="{effort}"']
            cmd += ["-"]  # 提示從 stdin 讀
            t0 = time.time()
            _run(cmd, prompt, cwd=tmp)
            text = out_file.read_text(encoding="utf-8") if out_file.exists() else ""
        return conform(extract_json(text), schema), {"seconds": round(time.time() - t0),
                                                     "model": self.model or "codex 預設模型"}


# ---------------------------------------------------------------- Gemini CLI
class GeminiCLIBackend:
    """`gemini -p`：用 Google 帳號登入的 Gemini CLI。沒有 schema 參數，靠提示要求 JSON，再整理成 schema 形狀。
    不傳圖片。"""

    name = "gemini-cli"

    def __init__(self, model: str | None = None, effort: str | None = None, exe: str | None = None):
        self.exe = exe or os.environ.get("GRADER_GEMINI_PATH") or shutil.which("gemini")
        if not self.exe:
            raise SystemExit("找不到 gemini 指令。請先安裝 Gemini CLI（npm install -g @google/gemini-cli）並登入。")
        self.model = model

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 0) -> tuple[dict, dict]:
        prompt = flatten(system, content, schema, include_schema_text=True)
        prompt += "\n\n（此後端未提供圖片；圖的檢核點請依文字描述判斷，無法判斷時 status 填 na。）"
        # plan = 唯讀不執行工具；工作目錄是空的暫存資料夾，--skip-trust 讓 headless 模式能在這裡執行
        cmd = [self.exe, "--output-format", "json", "--approval-mode", "plan", "--skip-trust"]
        if self.model:
            cmd += ["-m", self.model]
        cmd += ["-p", "請依照標準輸入中的指示完成審查。"]
        t0 = time.time()
        with tempfile.TemporaryDirectory(prefix="grader_") as tmp:
            proc = _run(cmd, prompt, cwd=tmp)
        try:
            text = json.loads(proc.stdout_text).get("response", "")
        except json.JSONDecodeError:
            text = proc.stdout_text
        return conform(extract_json(text), schema), {"seconds": round(time.time() - t0),
                                                     "model": self.model or "gemini-cli 預設模型"}


# ---------------------------------------------------------------- Gemini API（免費額度）
class GeminiAPIBackend:
    """Google Gemini API，只用標準函式庫（不需安裝套件）。金鑰從 GEMINI_API_KEY 或 GOOGLE_API_KEY 讀取。
    模型名稱會更新，預設值若失效請用 --model 指定（到 Google AI Studio 查目前可用的免費模型）。"""

    name = "gemini-api"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    DEFAULT_MODEL = "gemini-2.5-flash"

    def __init__(self, model: str | None = None, effort: str | None = None):
        self.key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self.key:
            raise SystemExit("找不到 GEMINI_API_KEY。請到 Google AI Studio 建立金鑰後設定：\n"
                             '  $env:GEMINI_API_KEY = "..."')
        self.model = model or self.DEFAULT_MODEL

    def complete_json(self, system: str, content: list[dict], schema: dict,
                      meta: dict | None = None, max_tokens: int = 0) -> tuple[dict, dict]:
        parts = []
        for b in content:
            if b["type"] == "text":
                parts.append({"text": b["text"]})
            elif b["type"] == "image":
                parts.append({"inline_data": {"mime_type": b["source"]["media_type"], "data": b["source"]["data"]}})
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema}}
        t0 = time.time()
        try:
            resp = self._post(body)
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            # 舊版 API 不認得 responseJsonSchema：改成只要求 JSON，schema 寫進提示
            body["generationConfig"] = {"responseMimeType": "application/json"}
            parts.append({"text": "輸出必須符合以下 JSON Schema：\n" + json.dumps(schema, ensure_ascii=False)})
            resp = self._post(body)
        cand = (resp.get("candidates") or [{}])[0]
        if cand.get("finishReason") not in (None, "STOP"):
            raise RuntimeError(f"Gemini 未正常結束：{cand.get('finishReason')}")
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        um = resp.get("usageMetadata", {})
        return conform(extract_json(text), schema), {
            "input_tokens": um.get("promptTokenCount", 0), "output_tokens": um.get("candidatesTokenCount", 0),
            "cache_read_input_tokens": um.get("cachedContentTokenCount", 0), "cache_creation_input_tokens": 0,
            "seconds": round(time.time() - t0), "model": self.model}

    def _post(self, body: dict, retries: int = 3) -> dict:
        req = urllib.request.Request(self.URL.format(model=self.model), method="POST",
                                     data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        for attempt in range(retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 503) and attempt < retries:  # 免費額度常遇到速率限制
                    time.sleep(30 * (attempt + 1))
                    continue
                detail = e.read().decode("utf-8", errors="replace")[:800]
                if e.code == 400:
                    raise urllib.error.HTTPError(e.url, e.code, detail, e.headers, None) from None
                raise RuntimeError(f"Gemini API 錯誤 {e.code}：{detail}") from None
        raise RuntimeError("Gemini API 重試多次仍失敗")
