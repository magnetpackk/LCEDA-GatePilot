"""Runtime bridge for JLCEDA Pro CLI (`lceda-pro` / `easyeda-pro`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


MIN_SUPPORTED_VERSION = (4, 1, 70)
VERIFIED_VERSION = (4, 1, 126)

WINDOWS_DEFAULT_PATHS = (
    r"D:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"D:\Program Files\easyeda-pro\easyeda-pro.exe",
    r"C:\Program Files\easyeda-pro\easyeda-pro.exe",
)


class EdaBridgeError(RuntimeError):
    """Raised when JLCEDA Pro CLI fails or returns invalid output."""


@dataclass
class CliCommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    envelope: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        if self.envelope is not None:
            return bool(self.envelope.get("ok")) and self.returncode == 0
        return self.returncode == 0


@dataclass
class ValidationReport:
    file_path: str
    ok: bool
    errors: int = 0
    warnings: int = 0
    problems: list[dict[str, Any]] = field(default_factory=list)
    bom: bool = False
    crlf: bool = False
    records: int = 0
    raw_envelope: dict[str, Any] = field(default_factory=dict)


def parse_version_tuple(version_str: str) -> tuple[int, int, int] | None:
    """Parse strings like 'JLCEDA Pro 4.1.126.e878aa07' or 'v41.2.1'."""
    for token in version_str.replace("v", "").split():
        parts = token.split(".")
        if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]):
            return int(parts[0]), int(parts[1]), int(parts[2])
    return None


class EdaBridge:
    """Cross-platform wrapper around JLCEDA Pro desktop CLI."""

    def __init__(self, exe_path: str | Path | None = None, timeout_s: float = 30.0) -> None:
        self.explicit_exe = Path(exe_path) if exe_path else None
        if self.explicit_exe is not None and not self.explicit_exe.is_file():
            raise EdaBridgeError(f"显式指定的嘉立创 EDA 可执行文件不存在：{self.explicit_exe}")
        self.exe_path = self.explicit_exe if self.explicit_exe is not None else self.discover_executable(None)
        self.timeout_s = timeout_s

    @staticmethod
    def discover_executable(explicit: str | Path | None = None) -> Path | None:
        candidates: list[Path] = []
        if explicit:
            candidates.append(Path(explicit))
        env_path = os.environ.get("LCEDA_PRO_PATH") or os.environ.get("EASYEDA_PRO_PATH")
        if env_path:
            candidates.append(Path(env_path))
        for name in ("lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
        for p in WINDOWS_DEFAULT_PATHS:
            candidates.append(Path(p))
        for c in candidates:
            if c.is_file():
                return c
        return None

    def _require_exe(self) -> Path:
        if not self.exe_path or not self.exe_path.is_file():
            raise EdaBridgeError(
                "未找到嘉立创 EDA 专业版可执行文件 (lceda-pro / easyeda-pro)。"
                "请安装 >= v4.1.70 桌面端或设置环境变量 LCEDA_PRO_PATH。"
            )
        return self.exe_path

    def run_raw(self, args: list[str], expect_json: bool = True, timeout_s: float | None = None) -> CliCommandResult:
        exe = self._require_exe()
        effective_timeout = timeout_s if timeout_s is not None else self.timeout_s
        argv = [str(exe), *args]
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                timeout=effective_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise EdaBridgeError(f"CLI 命令执行超时 ({effective_timeout}s): {' '.join(args)}") from exc
        except OSError as exc:
            raise EdaBridgeError(f"无法启动 CLI: {exc}") from exc

        try:
            stdout = proc.stdout.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise EdaBridgeError(
                f"CLI stdout 非合法 UTF-8 编码（已拒绝静默替换以免破坏 JSON）：{exc}"
            ) from exc
        stderr = proc.stderr.decode("utf-8", errors="replace")

        envelope: dict[str, Any] | None = None
        if expect_json:
            stripped = stdout.strip()
            json_line = ""
            if stripped.startswith("{"):
                json_line = stripped
            else:
                for line in reversed(stripped.splitlines()):
                    s = line.strip()
                    if s.startswith("{") and s.endswith("}"):
                        json_line = s
                        break
            if json_line:
                try:
                    envelope = json.loads(json_line)
                except json.JSONDecodeError as exc:
                    raise EdaBridgeError(f"CLI 返回非法的 JSON envelope: {exc}\n原文: {json_line[:300]}") from exc
        return CliCommandResult(
            argv=argv,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            envelope=envelope,
        )

    def get_help_header(self) -> dict[str, Any]:
        res = self.run_raw(["--help"], expect_json=False)
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        header = lines[0] if lines else ""
        ver = parse_version_tuple(header)
        return {
            "header": header,
            "version_tuple": ver,
            "meets_minimum": ver is not None and ver >= MIN_SUPPORTED_VERSION,
            "matches_verified": ver is not None and ver >= VERIFIED_VERSION,
            "help_preview": "\n".join(lines[:40]),
        }

    def doctor(self) -> dict[str, Any]:
        res = self.run_raw(["doctor"], expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"doctor 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        return res.envelope

    def query_doc(self, namespace: str, class_name: str | None = None, search: str | None = None) -> dict[str, Any]:
        if namespace not in ("api", "external", "format"):
            raise ValueError(f"Unsupported doc namespace: {namespace}")
        args = ["doc", namespace]
        if class_name:
            args.extend(["--class-name", class_name])
        elif search:
            args.extend(["--search", search])
        res = self.run_raw(args, expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"doc {namespace} 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        return res.envelope

    def validate_file(
        self,
        file_path: str | Path,
        lenient: bool = False,
        max_problems: int = 50,
    ) -> ValidationReport:
        fp = Path(file_path).resolve()
        args = ["format", "validate", "--file", fp.as_posix(), "--max-problems", str(max_problems)]
        if lenient:
            args.append("--lenient")
        res = self.run_raw(args, expect_json=True)
        env = res.envelope or {}
        val = env.get("value") if isinstance(env.get("value"), dict) else {}
        summary = val.get("summary") if isinstance(val.get("summary"), dict) else {}
        inp = val.get("input") if isinstance(val.get("input"), dict) else {}
        problems = val.get("problems") if isinstance(val.get("problems"), list) else []
        ok = bool(env.get("ok")) and bool(val.get("ok")) and res.returncode == 0
        raw_err = summary.get("errors")
        errors = int(raw_err) if raw_err is not None else (0 if ok else max(1, len(problems)))
        raw_warn = summary.get("warnings")
        warnings = int(raw_warn) if raw_warn is not None else 0
        return ValidationReport(
            file_path=fp.as_posix(),
            ok=ok and errors == 0,
            errors=errors,
            warnings=warnings,
            problems=problems,
            bom=bool(inp.get("bom", False)),
            crlf=bool(inp.get("crlf", False)),
            records=int(inp.get("records", 0) or 0),
            raw_envelope=env,
        )

    def validate_project(self, project_dir: str | Path, lenient: bool = False) -> list[ValidationReport]:
        root = Path(project_dir)
        targets = sorted(
            [*root.rglob("*.esch2"), *root.rglob("*.epcb2"), *root.rglob("*.epan2")],
            key=lambda p: p.as_posix(),
        )
        return [self.validate_file(t, lenient=lenient) for t in targets]

    def mcp_help(self) -> str:
        res = self.run_raw(["--mcp", "--help"], expect_json=False)
        return res.stdout


class SessionContext:
    """Context manager ensuring CLI-opened editor sessions are closed cleanly."""

    def __init__(self, bridge: EdaBridge, project_path: str | Path | None = None, headless: bool = True) -> None:
        self.bridge = bridge
        self.project_path = Path(project_path).resolve() if project_path else None
        self.headless = headless
        self.session_id: str | None = None

    def __enter__(self) -> "SessionContext":
        args = ["open"]
        if self.project_path:
            args.extend(["--path", self.project_path.as_posix()])
        if self.headless:
            args.append("--headless")
        res = self.bridge.run_raw(args, expect_json=True, timeout_s=60.0)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"打开会话失败：{res.envelope or res.stderr or res.stdout}")
        val = res.envelope.get("value")
        if isinstance(val, dict):
            self.session_id = val.get("sessionId") or val.get("id")
        elif isinstance(val, str):
            self.session_id = val
        if not self.session_id:
            raise EdaBridgeError(f"open 成功但未返回 sessionId: {res.envelope}")
        return self

    def invoke(self, script: str, ext_uuid: str = "eda") -> dict[str, Any]:
        if not self.session_id:
            raise EdaBridgeError("会话尚未打开")
        res = self.bridge.run_raw(
            ["invoke", "--session-id", self.session_id, "--ext-uuid", ext_uuid, "--code", script],
            expect_json=True,
            timeout_s=60.0,
        )
        if not res.envelope:
            raise EdaBridgeError(f"invoke 未返回 JSON: {res.stdout or res.stderr}")
        return res.envelope

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self.session_id:
            closed = False
            try:
                res = self.bridge.run_raw(["session", "close", "--session-id", self.session_id, "--destroy"], expect_json=True)
                closed = res.ok
            except EdaBridgeError:
                closed = False
            if not closed:
                try:
                    self.bridge.run_raw(["session", "abort", "--session-id", self.session_id], expect_json=True)
                except EdaBridgeError:
                    pass
            self.session_id = None
