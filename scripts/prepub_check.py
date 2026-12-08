# Copyright 2026 xentire
# SPDX-License-Identifier: Apache-2.0
#
# Part of the DataAgent Python agent service, a derivative work of
# spring-ai-alibaba-data-agent (Copyright 2024-2026 the original author or authors).
# See NOTICE and docs/ATTRIBUTION.md at the repository root.
"""发布前自检：许可证文件齐不齐、有没有把密钥/本机路径带上去。

为什么需要它：`.gitignore` 只保护 `git add .` 这一条路径。用 GitHub 网页上传、
拖拽压缩包、`git add -f` 都会绕过它；而"附件里带着一个真实数据库密码"这种事，
事后删提交是删不掉的。

分层原则：
  * ERROR —— 会被正常提交的文件里出现了疑似真实密钥，必须处理
  * WARN  —— 已被 .gitignore 覆盖的本地文件含口令（别打包上传）、本机绝对路径、缺版权头

用法：
    python scripts/prepub_check.py            # 只报告
    python scripts/prepub_check.py --strict   # 有 ERROR 时返回非 0（可挂 pre-commit）
"""

from __future__ import annotations

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKIP_DIRS = {
    ".git",
    ".idea",
    ".venv",
    "venv",
    "node_modules",
    ".nuxt",
    ".output",
    "target",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".workbuddy",
    ".pnpm-store",
    "vectorstore",
    "uploads",
}

TEXT_SUFFIXES = {
    ".md", ".txt", ".py", ".java", ".ts", ".js", ".vue", ".json", ".yml", ".yaml",
    ".xml", ".toml", ".properties", ".sql", ".sh", ".ps1", ".env", ".example", ".conf",
    ".html", ".css", ".mjs",
}

# 已被 .gitignore 覆盖、只应存在于本机的路径（与 .gitignore 保持同步的最小子集）
LOCAL_ONLY_FILES = {"agent-service/.env", "scripts/dev/local.env"}
LOCAL_ONLY_PREFIXES = (".run/", ".idea/")

# 开发环境默认值：不是秘密，但要能一眼看出来"生产必须改"
DEV_DEFAULTS = {
    "postgres", "mysql", "root", "password", "passwd", "changeme", "devpass",
    "admin", "test", "secret", "dev-service-token", "dev-hmac-secret",
}

SECRET_RULES = [
    (re.compile(r"sk-[A-Za-z0-9]{20,}"), "疑似 OpenAI / DeepSeek 风格 API key"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "疑似 AWS Access Key"),
    (re.compile(r"ghp_[A-Za-z0-9]{30,}"), "疑似 GitHub token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "私钥"),
]

PASSWORD_ASSIGN = re.compile(
    r"(?i)\b(password|passwd|pwd)\b\s*[=:]\s*[\"']?([^\s\"'#,;)]{6,})"
)
TOKEN_ASSIGN = re.compile(
    r"(?i)\b(secret|token|api[_-]?key)\b\s*[=:]\s*[\"']([^\"']{12,})[\"']"
)

LOCAL_PATH = re.compile(r"[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9_.\-]+")
REQUIRED_FILES = ("LICENSE", "NOTICE")


def is_local_only(name: str) -> bool:
    return name in LOCAL_ONLY_FILES or name.startswith(LOCAL_ONLY_PREFIXES)


def looks_like_variable(value: str, key: str) -> bool:
    """`password = password`、`PASSWORD = $Matches[1].Trim(` 这类是引用不是字面量。"""
    low = value.lower()
    if low == key.lower():
        return True
    return any(token in value for token in ("$", "%", "{", "}", "<", ">", "(", ")")) or "=" in value


def is_dev_default(value: str) -> bool:
    low = value.lower().strip("\"'")
    if low in DEV_DEFAULTS:
        return True
    if low.startswith(("dev-", "test-", "example", "your-", "replace", "change")):
        return True
    # 测试里的占位 key，例如 sk-abcdefghijklmnopqrstuvwxyz123456
    if "abcdefghijklmnop" in low:
        return True
    return "xxxx" in low or "****" in low


# 自检脚本自身含有规则字面量，不扫自己
SELF_SKIP = {"scripts/prepub_check.py"}


def iter_files() -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            suffix = os.path.splitext(name)[1].lower()
            if suffix in TEXT_SUFFIXES or name.endswith(".env.example"):
                out.append(os.path.join(dirpath, name))
    return out


def rel(path: str) -> str:
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def scan_text(name: str, text: str, errors: list[str], warns: list[str]) -> None:
    local_only = is_local_only(name)

    def report(message: str, value: str) -> None:
        if local_only:
            warns.append(
                f"[local] {name} 含明文口令（已被 .gitignore 覆盖）：上传时不要打包整个目录，"
                f"也不要 git add -f"
            )
        else:
            errors.append(f"[secret] {name} {message} -> {value[:50]}")

    for pattern, desc in SECRET_RULES:
        for match in pattern.finditer(text):
            snippet = match.group(0)
            if is_dev_default(snippet):
                continue
            line_no = text.count("\n", 0, match.start()) + 1
            report(f"第 {line_no} 行{desc}", snippet)
            break

    for key, value in PASSWORD_ASSIGN.findall(text):
        if looks_like_variable(value, key) or is_dev_default(value):
            continue
        line_no = text.count("\n", 0, text.find(value)) + 1
        report(f"第 {line_no} 行明文口令", value)
        break

    for _key, value in TOKEN_ASSIGN.findall(text):
        if is_dev_default(value) or value.lower().startswith(("test-", "dev-")):
            continue
        line_no = text.count("\n", 0, text.find(value)) + 1
        report(f"第 {line_no} 行明文密钥", value)
        break

    for match in LOCAL_PATH.finditer(text):
        if local_only:
            continue
        line_no = text.count("\n", 0, match.start()) + 1
        warns.append(f"[path] {name}:{line_no} 出现本机绝对路径 -> {match.group(0)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true", help="有 ERROR 时返回 1")
    args = parser.parse_args()

    errors: list[str] = []
    warns: list[str] = []

    # 1. 许可证文件
    for name in REQUIRED_FILES:
        if not os.path.exists(os.path.join(ROOT, name)):
            errors.append(f"[license] 缺少 {name}")
    lic_path = os.path.join(ROOT, "LICENSE")
    if os.path.exists(lic_path):
        license_text = open(lic_path, encoding="utf-8", errors="replace").read()
        for needle, why in [
            ("Apache License", "缺少 Apache 2.0 正文"),
            ("langgraph4j", "缺少 langgraph4j(MIT) 归属声明"),
            ("MIT License", "缺少 MIT 许可全文"),
        ]:
            if needle not in license_text:
                errors.append(f"[license] LICENSE 中{why}")
    notice_path = os.path.join(ROOT, "NOTICE")
    if os.path.exists(notice_path):
        notice_text = open(notice_path, encoding="utf-8", errors="replace").read()
        if "spring-ai-alibaba" not in notice_text.lower():
            errors.append("[license] NOTICE 未声明上游来源")

    # 2. 密钥与本机路径
    java_missing: list[str] = []
    py_missing: list[str] = []
    for path in iter_files():
        name = rel(path)
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if name not in SELF_SKIP:
            scan_text(name, text, errors, warns)
        if name.endswith(".java") and "Licensed under the Apache License" not in text[:600]:
            java_missing.append(name)
        elif name.endswith(".py"):
            head = text[:600]
            if "SPDX-License-Identifier" not in head and "Copyright" not in head:
                py_missing.append(name)

    # 3. 文件头
    if java_missing:
        errors.append(f"[header] {len(java_missing)} 个 Java 文件缺少 Apache 许可头，例如 {java_missing[:3]}")
    if py_missing:
        warns.append(f"[header] {len(py_missing)} 个 Python 文件缺少版权头，例如 {py_missing[:3]}")

    # 4. 本地凭据副本仍存在
    for name in sorted(LOCAL_ONLY_FILES):
        if os.path.exists(os.path.join(ROOT, name)):
            warns.append(f"[ignore] {name} 存在本地副本；提交时依赖 .gitignore，切勿 git add -f")

    print("=" * 72)
    print(f"发布前自检：{len(errors)} error / {len(warns)} warning")
    print("=" * 72)
    for item in errors:
        print("ERROR  ", item)
    for item in warns:
        print("WARN   ", item)
    if not errors and not warns:
        print("全部通过：许可证文件齐全，未发现明文密钥与本机路径。")
    elif not errors:
        print("\n没有阻断项。WARN 里前两类是本地文件与路径，确认不会被一起上传即可。")

    return 1 if (args.strict and errors) else 0


if __name__ == "__main__":
    sys.exit(main())
