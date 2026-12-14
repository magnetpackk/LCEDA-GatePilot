"""Multi-vendor LLM & local CLI agent adapters for hardware review & benchmark."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "review_finding_v1"

ALLOWED_CATEGORIES = (
    "POWER_RAIL",
    "PIN_STRAPPING",
    "AUDIO_RF_LAYOUT",
    "DFM_SILK_MASK",
    "BOM_SUPPLY",
    "SCHEMATIC_NETLIST",
    "OTHER",
)

ALLOWED_SEVERITIES = ("P0", "P1", "P2", "INFO")


@dataclass
class ProviderSpec:
    vendor_id: str
    protocol: str  # openai_compat | anthropic | gemini | local_codex | local_devin | mock
    model: str
    base_url: str = ""
    api_key_env: str = ""
    timeout_s: float = 120.0
    temperature: float = 0.0
    max_tokens: int = 8192
    extra_headers: dict[str, str] = field(default_factory=dict)
    reasoning_effort: str = ""
    api_key_override: str | None = None


# 预置主流国产、国际 API 与本机 Agent 厂商（兼容官方"十余家实测兼容"评测矩阵）
VENDOR_PRESETS: dict[str, dict[str, str]] = {
    "deepseek": {
        "protocol": "openai_compat",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
    },
    "qwen": {
        "protocol": "openai_compat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "api_key_env": "DASHSCOPE_API_KEY",
        "model": "qwen-plus",
    },
    "glm": {
        "protocol": "openai_compat",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "api_key_env": "ZHIPU_API_KEY",
        "model": "glm-4-plus",
    },
    "kimi": {
        "protocol": "openai_compat",
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        "api_key_env": "MOONSHOT_API_KEY",
        "model": "moonshot-v1-8k",
    },
    "doubao": {
        "protocol": "openai_compat",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "api_key_env": "ARK_API_KEY",
        "model": "doubao-pro-32k",
    },
    "hunyuan": {
        "protocol": "openai_compat",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
        "api_key_env": "HUNYUAN_API_KEY",
        "model": "hunyuan-turbo",
    },
    "wenxin": {
        "protocol": "openai_compat",
        "base_url": "https://qianfan.baidubce.com/v2/chat/completions",
        "api_key_env": "QIANFAN_API_KEY",
        "model": "ernie-4.0-8k",
    },
    "minimax": {
        "protocol": "openai_compat",
        "base_url": "https://api.minimax.chat/v1/text/chatcompletion_v2",
        "api_key_env": "MINIMAX_API_KEY",
        "model": "MiniMax-Text-01",
    },
    "yi": {
        "protocol": "openai_compat",
        "base_url": "https://api.lingyiwanwu.com/v1/chat/completions",
        "api_key_env": "YI_API_KEY",
        "model": "yi-large",
    },
    "siliconflow": {
        "protocol": "openai_compat",
        "base_url": "https://api.siliconflow.cn/v1/chat/completions",
        "api_key_env": "SILICONFLOW_API_KEY",
        "model": "Qwen/Qwen2.5-72B-Instruct",
    },
    "openrouter": {
        "protocol": "openai_compat",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "api_key_env": "OPENROUTER_API_KEY",
        "model": "openai/gpt-4o-mini",
    },
    "openai": {
        "protocol": "openai_compat",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "api_key_env": "OPENAI_API_KEY",
        "model": "gpt-4o",
    },
    "anthropic": {
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1/messages",
        "api_key_env": "ANTHROPIC_API_KEY",
        "model": "claude-3-7-sonnet-latest",
    },
    "gemini": {
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "api_key_env": "GEMINI_API_KEY",
        "model": "gemini-2.5-flash",
    },
    "ollama": {
        "protocol": "openai_compat",
        "base_url": "http://127.0.0.1:11434/v1/chat/completions",
        "api_key_env": "",
        "model": "qwen2.5:14b",
    },
    "codex_sol": {
        "protocol": "local_codex",
        "base_url": "local://codex.cmd",
        "api_key_env": "",
        "model": "gpt-6.2-sol",
    },
    "devin_opus": {
        "protocol": "local_devin",
        "base_url": "local://devin.exe",
        "api_key_env": "",
        "model": "claude-opus-5-5-high",
    },
    "devin_swe": {
        "protocol": "local_devin",
        "base_url": "local://devin.exe",
        "api_key_env": "",
        "model": "swe-2-1-high",
    },
    "devin_gemini": {
        "protocol": "local_devin",
        "base_url": "local://devin.exe",
        "api_key_env": "",
        "model": "gemini-4-neon-high",
    },
}


@dataclass
class ProviderResponse:
    vendor_id: str
    protocol: str
    requested_model: str
    returned_model: str
    status: str  # OK | TIMEOUT | RATE_LIMIT | AUTH_ERROR | HTTP_ERROR | PARSE_ERROR | SCHEMA_ERROR | CLI_MISSING
    raw_text: str = ""
    error_message: str = ""
    latency_ms: int = 0
    request_id: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    sandbox_isolated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def spec_from_preset(vendor_id: str, model_override: str | None = None, timeout_s: float = 180.0) -> ProviderSpec:
    if vendor_id not in VENDOR_PRESETS:
        raise ValueError(f"未知预设厂商 {vendor_id}，可用：{sorted(VENDOR_PRESETS)}")
    p = VENDOR_PRESETS[vendor_id]
    return ProviderSpec(
        vendor_id=vendor_id,
        protocol=p["protocol"],
        model=model_override or p["model"],
        base_url=p["base_url"],
        api_key_env=p["api_key_env"],
        timeout_s=timeout_s,
    )


def _http_post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout_s: float) -> tuple[int, dict[str, str], dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "LCEDA-GatePilot/0.1.0",
        **headers,
    }
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, resp_headers, body
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise _HttpFailure(exc.code, err_body) from exc


class _HttpFailure(RuntimeError):
    def __init__(self, code: int, body: str) -> None:
        safe_body = _sanitize_error(body)
        super().__init__(f"HTTP {code}: {safe_body[:400]}")
        self.code = code
        self.body = safe_body


def _classify_http_status(code: int) -> str:
    if code == 429:
        return "RATE_LIMIT"
    if code in (401, 403):
        return "AUTH_ERROR"
    return "HTTP_ERROR"


_SECRET_PATTERNS = (
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{6,}"),
    re.compile(r"(?i)(x-api-key\s*[:=]\s*)[A-Za-z0-9._-]{6,}"),
    re.compile(r"(?i)([?&](?:key|api_key|token)=)[^\s&\"']+"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{16,}"),
)


def _sanitize_error(msg: str, api_key: str = "") -> str:
    """脱敏异常信息与输出文本中可能携带的 API Key / Bearer 凭证片段，防止写入 manifest 或报告泄漏。"""
    cleaned = str(msg or "")
    if api_key and api_key in cleaned:
        cleaned = cleaned.replace(api_key, "***")
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 1:
            cleaned = pat.sub(r"\1***", cleaned)
        else:
            cleaned = pat.sub("***", cleaned)
    return cleaned


def _call_openai_compat(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> ProviderResponse:
    t0 = time.monotonic()
    api_key = spec.api_key_override or (os.environ.get(spec.api_key_env, "") if spec.api_key_env else "")
    if spec.api_key_env and not api_key and spec.vendor_id != "ollama":
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="AUTH_ERROR",
            error_message=f"缺少环境变量 {spec.api_key_env}",
        )
    headers = dict(spec.extra_headers)
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": spec.model,
        "temperature": spec.temperature,
        "max_tokens": spec.max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    if spec.reasoning_effort:
        payload["reasoning_effort"] = spec.reasoning_effort
    try:
        _, rh, body = _http_post_json(spec.base_url, headers, payload, spec.timeout_s)
    except _HttpFailure as exc:
        # 部分 OpenAI 兼容网关不支持 response_format / reasoning_effort，降级去掉对应字段重试一次
        stripped = False
        if exc.code == 400 and "response_format" in exc.body and "response_format" in payload:
            payload.pop("response_format", None)
            stripped = True
        if exc.code == 400 and "reasoning_effort" in exc.body and "reasoning_effort" in payload:
            payload.pop("reasoning_effort", None)
            stripped = True
        if stripped:
            try:
                _, rh, body = _http_post_json(spec.base_url, headers, payload, spec.timeout_s)
            except _HttpFailure as exc2:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status=_classify_http_status(exc2.code),
                    error_message=_sanitize_error(str(exc2), api_key),
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
            except (TimeoutError, urllib.error.URLError) as exc2:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status="TIMEOUT",
                    error_message=_sanitize_error(str(exc2), api_key),
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
        else:
            return ProviderResponse(
                vendor_id=spec.vendor_id,
                protocol=spec.protocol,
                requested_model=spec.model,
                returned_model="",
                status=_classify_http_status(exc.code),
                error_message=_sanitize_error(str(exc), api_key),
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
    except (TimeoutError, urllib.error.URLError) as exc:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="TIMEOUT",
            error_message=_sanitize_error(str(exc), api_key),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )

    text = ""
    choices = body.get("choices") or []
    if choices and isinstance(choices[0], dict):
        text = str((choices[0].get("message") or {}).get("content") or "")
    return ProviderResponse(
        vendor_id=spec.vendor_id,
        protocol=spec.protocol,
        requested_model=spec.model,
        returned_model=str(body.get("model") or spec.model),
        status="OK" if text.strip() else "PARSE_ERROR",
        raw_text=text,
        latency_ms=int((time.monotonic() - t0) * 1000),
        request_id=str(body.get("id") or rh.get("x-request-id") or ""),
        usage=body.get("usage") if isinstance(body.get("usage"), dict) else {},
    )


def _call_anthropic(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> ProviderResponse:
    t0 = time.monotonic()
    api_key = spec.api_key_override or os.environ.get(spec.api_key_env, "")
    if not api_key:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="AUTH_ERROR",
            error_message=f"缺少环境变量 {spec.api_key_env}",
        )
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", **spec.extra_headers}
    payload = {
        "model": spec.model,
        "max_tokens": spec.max_tokens,
        "temperature": spec.temperature,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    try:
        _, rh, body = _http_post_json(spec.base_url, headers, payload, spec.timeout_s)
    except _HttpFailure as exc:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status=_classify_http_status(exc.code),
            error_message=_sanitize_error(str(exc), api_key),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
    except (TimeoutError, urllib.error.URLError) as exc:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="TIMEOUT",
            error_message=_sanitize_error(str(exc), api_key),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
    parts = [c.get("text", "") for c in (body.get("content") or []) if isinstance(c, dict) and c.get("type") == "text"]
    text = "\n".join(parts)
    return ProviderResponse(
        vendor_id=spec.vendor_id,
        protocol=spec.protocol,
        requested_model=spec.model,
        returned_model=str(body.get("model") or spec.model),
        status="OK" if text.strip() else "PARSE_ERROR",
        raw_text=text,
        latency_ms=int((time.monotonic() - t0) * 1000),
        request_id=str(body.get("id") or rh.get("request-id") or ""),
        usage=body.get("usage") if isinstance(body.get("usage"), dict) else {},
    )


def _call_gemini(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> ProviderResponse:
    t0 = time.monotonic()
    api_key = spec.api_key_override or os.environ.get(spec.api_key_env, "")
    if not api_key:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="AUTH_ERROR",
            error_message=f"缺少环境变量 {spec.api_key_env}",
        )
    url = spec.base_url.format(model=spec.model)
    headers = {"x-goog-api-key": api_key, **spec.extra_headers}
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": spec.temperature, "responseMimeType": "application/json"},
    }
    try:
        _, _, body = _http_post_json(url, headers, payload, spec.timeout_s)
    except _HttpFailure as exc:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status=_classify_http_status(exc.code),
            error_message=_sanitize_error(str(exc), api_key),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
    except (TimeoutError, urllib.error.URLError) as exc:
        return ProviderResponse(
            vendor_id=spec.vendor_id,
            protocol=spec.protocol,
            requested_model=spec.model,
            returned_model="",
            status="TIMEOUT",
            error_message=_sanitize_error(str(exc), api_key),
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
    text = ""
    cands = body.get("candidates") or []
    if cands and isinstance(cands[0], dict):
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
    return ProviderResponse(
        vendor_id=spec.vendor_id,
        protocol=spec.protocol,
        requested_model=spec.model,
        returned_model=str(body.get("modelVersion") or spec.model),
        status="OK" if text.strip() else "PARSE_ERROR",
        raw_text=text,
        latency_ms=int((time.monotonic() - t0) * 1000),
        usage=body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else {},
    )


def _find_devin_exe() -> Path | None:
    candidates = [
        Path(r"D:\Program Files\Devin\resources\app\extensions\windsurf\devin\bin\devin.exe"),
        Path(r"C:\Program Files\Devin\resources\app\extensions\windsurf\devin\bin\devin.exe"),
    ]
    w = shutil.which("devin.exe") or shutil.which("devin")
    if w:
        candidates.insert(0, Path(w))
    return next((c for c in candidates if c.is_file()), None)


def _call_local_cli(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> ProviderResponse:
    """
    在仅包含当前脱敏 dossier.md 的隔离空临时目录运行本地 CLI（防止读取仓库标准答案或他人结果污染）。
    """
    t0 = time.monotonic()
    combined_prompt = f"{system_prompt}\n\nIMPORTANT: Do NOT invoke any file/shell/web tools. Respond strictly with the requested JSON based ONLY on the dossier text below.\n\n{user_prompt}"

    with tempfile.TemporaryDirectory(prefix="gatepilot_isolated_cli_", ignore_cleanup_errors=True) as td:
        sandbox = Path(td)
        (sandbox / "dossier.md").write_text(user_prompt, encoding="utf-8")

        if spec.protocol == "local_codex":
            codex_exe = shutil.which("codex.cmd") or shutil.which("codex")
            if not codex_exe:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status="CLI_MISSING",
                    error_message="未在 PATH 中找到 codex.cmd",
                    sandbox_isolated=True,
                )
            out_file = sandbox / "codex_out.txt"
            argv = [
                codex_exe,
                "exec",
                "-s",
                "read-only",
                "--skip-git-repo-check",
                "-c",
                f'model_reasoning_effort="{spec.reasoning_effort or "medium"}"',
            ]
            if spec.model and spec.model != "gpt-6.2-sol":
                argv.extend(["-m", spec.model])
            argv.extend([
                "-C",
                str(sandbox),
                "-o",
                str(out_file),
                "-",
            ])
            try:
                proc = subprocess.run(
                    argv,
                    input=combined_prompt.encode("utf-8"),
                    capture_output=True,
                    timeout=spec.timeout_s,
                    cwd=str(sandbox),
                )
            except subprocess.TimeoutExpired:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status="TIMEOUT",
                    error_message=f"Codex CLI 超时 ({spec.timeout_s}s)",
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    sandbox_isolated=True,
                )
            raw_out = out_file.read_text(encoding="utf-8", errors="replace") if out_file.is_file() else proc.stdout.decode("utf-8", errors="replace")
            ok = proc.returncode == 0 and bool(raw_out.strip())
            return ProviderResponse(
                vendor_id=spec.vendor_id,
                protocol=spec.protocol,
                requested_model=spec.model,
                returned_model=spec.model,
                status="OK" if ok else "HTTP_ERROR",
                raw_text=raw_out,
                error_message="" if ok else _sanitize_error(proc.stderr.decode("utf-8", errors="replace"))[:500],
                latency_ms=int((time.monotonic() - t0) * 1000),
                sandbox_isolated=True,
            )

        if spec.protocol == "local_devin":
            devin_exe = _find_devin_exe()
            if not devin_exe:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status="CLI_MISSING",
                    error_message="未找到 devin.exe",
                    sandbox_isolated=True,
                )
            argv = [
                str(devin_exe),
                "--model",
                spec.model,
                "--process-model",
                "in-process",
                "--permission-mode",
                "normal",
                "--respect-workspace-trust",
                "false",
                "--verbosity",
                "0",
                "-p",
            ]
            try:
                proc = subprocess.run(
                    argv,
                    input=combined_prompt.encode("utf-8"),
                    capture_output=True,
                    timeout=spec.timeout_s,
                    cwd=str(sandbox),
                )
            except subprocess.TimeoutExpired:
                return ProviderResponse(
                    vendor_id=spec.vendor_id,
                    protocol=spec.protocol,
                    requested_model=spec.model,
                    returned_model="",
                    status="TIMEOUT",
                    error_message=f"Devin CLI 超时 ({spec.timeout_s}s)",
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    sandbox_isolated=True,
                )
            raw_out = proc.stdout.decode("utf-8", errors="replace")
            ok = proc.returncode == 0 and bool(raw_out.strip())
            return ProviderResponse(
                vendor_id=spec.vendor_id,
                protocol=spec.protocol,
                requested_model=spec.model,
                returned_model=spec.model,
                status="OK" if ok else "HTTP_ERROR",
                raw_text=raw_out,
                error_message="" if ok else _sanitize_error(proc.stderr.decode("utf-8", errors="replace"))[:500],
                latency_ms=int((time.monotonic() - t0) * 1000),
                sandbox_isolated=True,
            )

    return ProviderResponse(
        vendor_id=spec.vendor_id,
        protocol=spec.protocol,
        requested_model=spec.model,
        returned_model="",
        status="CLI_MISSING",
        error_message=f"不支持的协议 {spec.protocol}",
    )


def invoke_provider(spec: ProviderSpec, system_prompt: str, user_prompt: str) -> ProviderResponse:
    if spec.protocol == "openai_compat":
        return _call_openai_compat(spec, system_prompt, user_prompt)
    if spec.protocol == "anthropic":
        return _call_anthropic(spec, system_prompt, user_prompt)
    if spec.protocol == "gemini":
        return _call_gemini(spec, system_prompt, user_prompt)
    if spec.protocol in ("local_codex", "local_devin"):
        return _call_local_cli(spec, system_prompt, user_prompt)
    raise ValueError(f"Unsupported provider protocol: {spec.protocol}")
