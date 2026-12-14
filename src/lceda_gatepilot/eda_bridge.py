"""Runtime bridge for JLCEDA Pro CLI (`lceda-pro` / `easyeda-pro`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


MIN_SUPPORTED_VERSION = (4, 1, 70)
SOURCE_API_MIN_VERSION = (4, 1, 83)
PERSIST_BARRIER_MIN_VERSION = (4, 1, 106)
WAIT_BARRIER_MIN_VERSION = (4, 1, 118)
VERIFIED_VERSION = (4, 1, 126)

WINDOWS_DEFAULT_PATHS = (
    r"D:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"D:\Program Files\easyeda-pro\easyeda-pro.exe",
    r"C:\Program Files\easyeda-pro\easyeda-pro.exe",
)
MACOS_DEFAULT_PATHS = (
    "/Applications/JLCEDA Pro.app/Contents/MacOS/JLCEDA Pro",
    "/Applications/EasyEDA Pro.app/Contents/MacOS/EasyEDA Pro",
)
LINUX_DEFAULT_PATHS = (
    "/opt/lceda-pro/lceda-pro",
    "/opt/easyeda-pro/easyeda-pro",
    "/usr/local/bin/lceda-pro",
    "/usr/local/bin/easyeda-pro",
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
            return (self.envelope.get("ok") is True) and self.returncode == 0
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


@dataclass
class CliInstallation:
    """Detected EasyEDA Pro / JLCEDA Pro desktop CLI installation."""

    distribution: str  # lceda-pro | easyeda-pro
    edition: str       # mainland | international
    product: str       # JLCEDA Pro | EasyEDA Pro
    install_dir: str
    executable: str
    command: str
    on_path: bool
    version: str | None = None
    version_tuple: tuple[int, int, int] | None = None
    build_id: str | None = None
    meets_minimum: bool = False
    supports_source_api: bool = False
    supports_wait_barriers: bool = False
    source: str = ""
    probe_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CliDetectionReport:
    """Summary of all detected EasyEDA Pro / JLCEDA Pro CLI installations."""

    ok: bool
    selected: CliInstallation | None = None
    ambiguous: bool = False
    installations: list[CliInstallation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "selected": self.selected.to_dict() if self.selected else None,
            "ambiguous": self.ambiguous,
            "installations": [item.to_dict() for item in self.installations],
            "warnings": list(self.warnings),
        }


def _classify_cli_executable(path: Path, allow_custom: bool = False) -> tuple[str, str, str] | None:
    stem = path.stem.lower()
    if any(tok in stem for tok in ("unins", "uninstall", "server")) or stem.endswith("sim"):
        return None
    if stem == "lceda-pro" or "jlceda" in stem:
        return "lceda-pro", "mainland", "JLCEDA Pro"
    if stem == "easyeda-pro" or "easyeda" in stem:
        return "easyeda-pro", "international", "EasyEDA Pro"
    if allow_custom:
        return stem, "custom", path.name
    return None


def _scan_windows_uninstall_candidates() -> list[tuple[str, Path]]:
    if not sys.platform.startswith("win"):
        return []
    try:
        import winreg
    except ImportError:
        return []
    found: list[tuple[str, Path]] = []
    reg_roots = (
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for root, subkey in reg_roots:
        try:
            with winreg.OpenKey(root, subkey) as hkey:
                count, _, _ = winreg.QueryInfoKey(hkey)
                for idx in range(count):
                    try:
                        name = winreg.EnumKey(hkey, idx)
                        with winreg.OpenKey(hkey, name) as item_key:
                            vals: dict[str, str] = {}
                            for field_name in ("DisplayName", "InstallLocation", "DisplayIcon", "UninstallString"):
                                try:
                                    v, _ = winreg.QueryValueEx(item_key, field_name)
                                    if isinstance(v, str):
                                        vals[field_name] = v
                                except OSError:
                                    pass
                            disp = vals.get("DisplayName", "")
                            if not any(k in disp.lower() for k in ("easyeda", "lceda", "嘉立创")):
                                continue
                            loc = vals.get("InstallLocation", "").strip().strip('"')
                            if loc:
                                loc_p = Path(loc)
                                for exe_name in ("lceda-pro.exe", "easyeda-pro.exe"):
                                    cand = loc_p / exe_name
                                    if cand.is_file():
                                        found.append(("registry:InstallLocation", cand))
                            for icon_key in ("DisplayIcon", "UninstallString"):
                                raw_v = vals.get(icon_key, "").strip()
                                if raw_v:
                                    cleaned = raw_v.split(",")[0].strip().strip('"')
                                    if cleaned.lower().endswith(("lceda-pro.exe", "easyeda-pro.exe")):
                                        cand = Path(cleaned)
                                        if cand.is_file():
                                            found.append((f"registry:{icon_key}", cand))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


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
        self._cached_help_info: dict[str, Any] | None = None

    @staticmethod
    def discover_executable(explicit: str | Path | None = None) -> Path | None:
        report = EdaBridge.detect_installations(explicit=explicit, probe_help=True)
        if report.selected:
            return Path(report.selected.executable)
        return None

    @staticmethod
    def detect_installations(
        explicit: str | Path | None = None,
        probe_help: bool = True,
        timeout_s: float = 15.0,
        extra_candidates: list[tuple[str, Path]] | None = None,
    ) -> CliDetectionReport:
        """Scan env/PATH/default dirs/registry and return structured installation report."""
        if explicit is not None and not Path(explicit).is_file():
            raise EdaBridgeError(f"显式指定的嘉立创 EDA 可执行文件不存在：{explicit}")
        raw_candidates: list[tuple[str, Path]] = []
        if explicit:
            raw_candidates.append(("explicit", Path(explicit)))
        for env_key in ("LCEDA_PRO_PATH", "EASYEDA_PRO_PATH"):
            env_val = os.environ.get(env_key)
            if env_val:
                raw_candidates.append((f"env:{env_key}", Path(env_val)))
        for name in ("lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"):
            found = shutil.which(name)
            if found:
                raw_candidates.append((f"PATH:{name}", Path(found)))
        for p in WINDOWS_DEFAULT_PATHS:
            raw_candidates.append(("default_path", Path(p)))
        if sys.platform == "darwin":
            for p in MACOS_DEFAULT_PATHS:
                raw_candidates.append(("default_path", Path(p)))
        elif sys.platform.startswith("linux"):
            for p in LINUX_DEFAULT_PATHS:
                raw_candidates.append(("default_path", Path(p)))
        raw_candidates.extend(_scan_windows_uninstall_candidates())
        if extra_candidates:
            raw_candidates.extend(extra_candidates)

        path_hits: set[str] = set()
        for cmd_name in ("lceda-pro", "easyeda-pro"):
            hit = shutil.which(cmd_name)
            if hit:
                try:
                    path_hits.add(str(Path(hit).resolve()).lower())
                except OSError:
                    path_hits.add(str(Path(hit)).lower())

        seen_paths: set[str] = set()
        installations: list[CliInstallation] = []
        warnings: list[str] = []

        for source, cand in raw_candidates:
            try:
                if not cand.is_file():
                    continue
                resolved = cand.resolve()
            except OSError:
                continue
            norm_key = str(resolved).lower()
            if norm_key in seen_paths:
                continue
            meta = _classify_cli_executable(resolved, allow_custom=(source == "explicit"))
            if not meta:
                continue
            seen_paths.add(norm_key)
            distribution, edition, product = meta
            install_dir = resolved.parent
            ver_file = install_dir / "version"
            build_id: str | None = None
            if ver_file.is_file():
                try:
                    build_id = ver_file.read_text(encoding="utf-8", errors="replace").strip() or None
                except OSError:
                    build_id = None

            ver_tuple: tuple[int, int, int] | None = None
            ver_str: str | None = None
            probe_err: str | None = None
            if probe_help:
                try:
                    proc = subprocess.run([str(resolved), "--help"], capture_output=True, timeout=timeout_s)
                    out = proc.stdout.decode("utf-8-sig", errors="replace")
                    first_line = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
                    ver_tuple = parse_version_tuple(first_line)
                    if ver_tuple is not None:
                        ver_str = ".".join(str(x) for x in ver_tuple)
                    elif proc.returncode != 0:
                        probe_err = f"exit={proc.returncode}"
                except (subprocess.TimeoutExpired, OSError) as exc:
                    probe_err = str(exc)

            on_path = norm_key in path_hits
            meets_min = ver_tuple >= MIN_SUPPORTED_VERSION if ver_tuple is not None else False
            supports_source = ver_tuple >= SOURCE_API_MIN_VERSION if ver_tuple is not None else False
            supports_barrier = ver_tuple >= WAIT_BARRIER_MIN_VERSION if ver_tuple is not None else False
            if probe_help and ver_tuple is not None and not meets_min:
                warnings.append(
                    f"{distribution} ({resolved.as_posix()}) 版本 {ver_str} 低于最低 CLI 要求 "
                    f"{'.'.join(str(x) for x in MIN_SUPPORTED_VERSION)}，请升级桌面端。"
                )
            elif probe_help and ver_tuple is not None and not supports_barrier:
                warnings.append(
                    f"{distribution} 版本 {ver_str} 低于 4.1.118，缺少部分 Source API 等待屏障；"
                    "请回退使用画布 API 并显式校验落盘结果。"
                )

            installations.append(
                CliInstallation(
                    distribution=distribution,
                    edition=edition,
                    product=product,
                    install_dir=install_dir.as_posix(),
                    executable=resolved.as_posix(),
                    command=distribution,
                    on_path=on_path,
                    version=ver_str,
                    version_tuple=ver_tuple,
                    build_id=build_id,
                    meets_minimum=meets_min,
                    supports_source_api=supports_source,
                    supports_wait_barriers=supports_barrier,
                    source=source,
                    probe_error=probe_err,
                )
            )

        distributions = {item.distribution for item in installations}
        ambiguous = len(distributions) > 1
        if ambiguous and explicit is None:
            warnings.append(
                "同时检测到多个不同版本安装，请显式指定 --eda-exe 或环境变量，严禁跨版本混用会话。"
            )
        elif ambiguous and explicit is not None:
            warnings.append(
                f"本机共存多个版本，当前已通过显式参数锁定 {installations[0].executable}（严禁跨版本混用会话）。"
            )

        selected: CliInstallation | None = None
        if explicit is not None:
            selected = installations[0] if installations else None
        elif installations:
            # Prefer installations meeting minimum CLI version, then env overrides, then mainland edition
            eligible = [i for i in installations if not probe_help or i.meets_minimum]
            pool = eligible or installations
            selected = sorted(
                pool,
                key=lambda i: (0 if i.source.startswith("env:") else 1, 0 if i.edition == "mainland" else 1),
            )[0]

        if selected and not selected.on_path:
            warnings.append(f"所选客户端 {selected.executable} 未在 PATH 中，建议传绝对路径或将其目录加入 PATH。")
        if not installations:
            warnings.append("未检测到嘉立创 EDA / EasyEDA Pro 桌面客户端 (>= v4.1.70)。")
        return CliDetectionReport(
            ok=selected is not None,
            selected=selected,
            ambiguous=ambiguous,
            installations=installations,
            warnings=warnings,
        )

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
            if stripped:
                parsed_dicts: list[dict[str, Any]] = []
                try:
                    whole = json.loads(stripped)
                    if isinstance(whole, dict):
                        parsed_dicts.append(whole)
                    else:
                        raise EdaBridgeError(f"CLI 返回非对象 JSON 类型：{type(whole).__name__}")
                except json.JSONDecodeError:
                    decoder = json.JSONDecoder()
                    pos = 0
                    unclosed_prefix_line = False
                    while pos < len(stripped):
                        brace = stripped.find("{", pos)
                        if brace < 0:
                            break
                        try:
                            obj, offset = decoder.raw_decode(stripped[brace:])
                            if isinstance(obj, dict):
                                if unclosed_prefix_line:
                                    raise EdaBridgeError("CLI stdout 包含前置截断 JSON 与后续疑似嵌套对象，已拒绝采信")
                                parsed_dicts.append(obj)
                            pos = brace + max(offset, 1)
                        except json.JSONDecodeError:
                            line_start = stripped.rfind("\n", 0, brace) + 1
                            prefix = stripped[line_start:brace]
                            looks_like_json = (not prefix.strip()) or bool(re.match(r'^\{\s*"', stripped[brace:]))
                            if looks_like_json:
                                raise EdaBridgeError(
                                    f"CLI 返回截断或非法的 JSON envelope\n原文: {stripped[brace:brace + 300]}"
                                ) from None
                            # Even non-JSON prefix line with unclosed '{' poisons subsequent lines
                            next_nl = stripped.find("\n", brace)
                            line_slice = stripped[brace : (next_nl if next_nl != -1 else len(stripped))]
                            if line_slice.count("{") > line_slice.count("}"):
                                unclosed_prefix_line = True
                            if next_nl < 0:
                                break
                            pos = next_nl + 1
                ok_dicts = [d for d in parsed_dicts if "ok" in d]
                if ok_dicts:
                    ok_vals = {d.get("ok") for d in ok_dicts if isinstance(d.get("ok"), bool)}
                    if len(ok_vals) > 1 or any(not isinstance(d.get("ok"), bool) for d in ok_dicts):
                        raise EdaBridgeError("CLI stdout 包含非法或相互冲突的 ok 状态响应")
                    if len(ok_dicts) > 1:
                        # Reject multiple multi-envelope responses with conflicting sub-results
                        val_ok_set = {
                            d["value"].get("ok")
                            for d in ok_dicts
                            if isinstance(d.get("value"), dict) and "ok" in d["value"]
                        }
                        if len(val_ok_set) > 1:
                            raise EdaBridgeError("CLI stdout 包含多份相互矛盾的响应结果")
                    envelope = ok_dicts[-1]
                elif parsed_dicts:
                    envelope = parsed_dicts[-1]
                if envelope is None and "{" in stripped:
                    raise EdaBridgeError(f"CLI 返回非法的 JSON envelope\n原文: {stripped[:300]}")
        return CliCommandResult(
            argv=argv,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            envelope=envelope,
        )

    def get_help_header(self, use_cache: bool = True) -> dict[str, Any]:
        if use_cache and self._cached_help_info is not None:
            return self._cached_help_info
        res = self.run_raw(["--help"], expect_json=False)
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        header = lines[0] if lines else ""
        ver = parse_version_tuple(header)
        info = {
            "header": header,
            "version_tuple": ver,
            "meets_minimum": ver is not None and ver >= MIN_SUPPORTED_VERSION,
            "matches_verified": ver is not None and ver >= VERIFIED_VERSION,
            "help_preview": "\n".join(lines[:40]),
        }
        self._cached_help_info = info
        return info

    def doctor(self) -> dict[str, Any]:
        res = self.run_raw(["doctor"], expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"doctor 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        return res.envelope

    def mode_query(self) -> dict[str, Any]:
        res = self.run_raw(["mode", "query"], expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"mode query 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        return res.envelope

    def session_list(self) -> dict[str, Any]:
        res = self.run_raw(["session", "list"], expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"session list 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        return res.envelope

    def query_doc(
        self,
        namespace: str,
        class_name: str | None = None,
        method_name: str | None = None,
        search: str | None = None,
        allow_full: bool = False,
    ) -> dict[str, Any]:
        if namespace not in ("api", "external", "format"):
            raise ValueError(f"Unsupported doc namespace: {namespace}")
        if search and (class_name or method_name):
            raise ValueError("--search 与 --class-name / --method-name 互斥，请遵循渐进式查询")
        if method_name and not class_name:
            raise ValueError("指定 --method-name 时必须同时指定 --class-name")
        if not allow_full and not class_name and not search:
            raise ValueError("禁止直接执行裸 doc 查询（易撑爆上下文）；请传 --search 或 --class-name 渐进查询")
        args = ["doc", namespace]
        if class_name:
            args.extend(["--class-name", class_name])
            if method_name:
                args.extend(["--method-name", method_name])
        elif search:
            args.extend(["--search", search])
        res = self.run_raw(args, expect_json=True)
        if not res.ok or not res.envelope:
            raise EdaBridgeError(f"doc {namespace} 调用失败 (rc={res.returncode})：{res.envelope or res.stdout or res.stderr}")
        env = dict(res.envelope)
        val = env.get("value")
        if search and isinstance(val, dict):
            matches = val.get("matches") if isinstance(val.get("matches"), list) else val.get("items")
            total = val.get("total")
            if isinstance(matches, list) and (
                len(matches) >= 50 or (isinstance(total, int) and total > len(matches))
            ):
                env["search_truncated"] = True
                env["hint"] = "搜索结果已达上限或被截断，请改用更精确的英文关键词或类前缀（如 SCH_/PCB_/DMT_）后逐级查询。"
        return env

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
        ok = (env.get("ok") is True) and (val.get("ok") is True) and res.returncode == 0
        raw_err = summary.get("errors")
        err_probs = sum(
            1
            for p in problems
            if isinstance(p, dict) and str(p.get("severity", "ERROR")).upper() in ("ERROR", "FATAL", "")
        )
        if raw_err is not None:
            errors = max(int(raw_err), err_probs)
        else:
            errors = err_probs if ok else max(1, err_probs or len(problems))
        raw_warn = summary.get("warnings")
        warnings = int(raw_warn) if raw_warn is not None else 0
        return ValidationReport(
            file_path=fp.as_posix(),
            ok=ok and errors == 0 and err_probs == 0,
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

    def invoke(
        self,
        script: str | None = None,
        ext_uuid: str = "eda",
        code_file: str | Path | None = None,
        timeout_s: float = 60.0,
    ) -> dict[str, Any]:
        if not self.session_id:
            raise EdaBridgeError("会话尚未打开")
        if code_file is None and script is None:
            raise ValueError("invoke 必须提供 script 或 code_file")

        temp_path: Path | None = None
        try:
            args = ["invoke", "--session", self.session_id, "--ext-uuid", ext_uuid]
            if timeout_s is not None:
                args.extend(["--timeout", str(max(1, int(timeout_s * 1000)))])
            if code_file is not None:
                args.extend(["--code-file", Path(code_file).resolve().as_posix()])
            elif script is not None and len(script) > 4000:
                fd, tmp_name = tempfile.mkstemp(prefix="lceda_invoke_", suffix=".js")
                os.close(fd)
                temp_path = Path(tmp_name)
                temp_path.write_text(script, encoding="utf-8")
                args.extend(["--code-file", temp_path.resolve().as_posix()])
            else:
                args.extend(["--code", script or ""])

            res = self.bridge.run_raw(args, expect_json=True, timeout_s=max(timeout_s + 5.0, 65.0))
            if not res.envelope:
                raise EdaBridgeError(f"invoke 未返回 JSON: {res.stdout or res.stderr}")
            if not res.ok:
                raise EdaBridgeError(f"invoke 执行失败 (rc={res.returncode})：{res.envelope}")
            return res.envelope
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _require_wait_barrier_support(self, min_version: tuple[int, int, int] = WAIT_BARRIER_MIN_VERSION) -> None:
        info = self.bridge.get_help_header()
        ver = info.get("version_tuple")
        if ver is None or tuple(ver) < min_version:
            raise EdaBridgeError(
                f"当前客户端版本 {ver} 低于所需等待屏障版本 {min_version}（未知版本按安全原则拒绝直接跳过屏障）"
            )

    def wait_for_persist_ready(self, project_id: str | None = None, timeout_ms: int = 30000) -> dict[str, Any]:
        """Await SCH_SourceDocument.waitForPersistReady so .eprj3 disk edits settle."""
        self._require_wait_barrier_support(PERSIST_BARRIER_MIN_VERSION)
        ms = max(1000, min(int(timeout_ms), 120000))
        if project_id:
            code = (
                f"const r = await eda.sch_SourceDocument.waitForPersistReady("
                f"{{ projectId: {json.dumps(project_id)}, timeoutMs: {ms} }});\n"
                f"if (!r || !r.ok) throw new Error('waitForPersistReady failed: ' + JSON.stringify(r));\n"
                f"return r.value ?? r;"
            )
        else:
            code = (
                "const p = await eda.dmt_Project.getCurrentProjectInfo();\n"
                "if (!p || !p.uuid) throw new Error('No active project info for waitForPersistReady');\n"
                "const r = await eda.sch_SourceDocument.waitForPersistReady("
                f"{{ projectId: p.uuid, timeoutMs: {ms} }});\n"
                "if (!r || !r.ok) throw new Error('waitForPersistReady failed: ' + JSON.stringify(r));\n"
                "return r.value ?? r;"
            )
        return self.invoke(code, timeout_s=ms / 1000.0 + 10.0)

    def wait_for_all_docs_consistent(self, timeout_ms: int = 30000) -> dict[str, Any]:
        """Await SCH_Document.waitForAllDocsConsistent before reading netlist/DRC/regions."""
        self._require_wait_barrier_support(WAIT_BARRIER_MIN_VERSION)
        ms = max(1000, min(int(timeout_ms), 120000))
        code = (
            f"const r = await eda.sch_Document.waitForAllDocsConsistent({{ timeoutMs: {ms} }});\n"
            "if (!r || !r.ok) throw new Error('waitForAllDocsConsistent failed: ' + JSON.stringify(r));\n"
            "return r.value ?? r;"
        )
        return self.invoke(code, timeout_s=ms / 1000.0 + 10.0)

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self.session_id:
            closed = False
            try:
                res = self.bridge.run_raw(["session", "close", "--session", self.session_id, "--destroy"], expect_json=True)
                closed = res.ok
            except EdaBridgeError:
                closed = False
            if not closed:
                try:
                    self.bridge.run_raw(["session", "abort", "--session", self.session_id], expect_json=True)
                except EdaBridgeError:
                    pass
            self.session_id = None
