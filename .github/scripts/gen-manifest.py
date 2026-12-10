# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""生成 manifest.json，供 index.html 读取。"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from fnmatch import fnmatchcase
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
UPSTREAMS_FILE = ROOT / ".github" / "upstreams.txt"
OUTPUT = ROOT / "manifest.json"
API = "https://api.github.com"


def api_get(path: str, token: str):
    req = urllib.request.Request(
        f"{API}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ipa-manifest-generator",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def get_release(upstream: str, ref: str, token: str) -> dict:
    if ref != "latest":
        return api_get(f"/repos/{upstream}/releases/tags/{ref}", token)

    release = api_get(f"/repos/{upstream}/releases/latest", token)
    if any(a["name"].lower().endswith(".ipa") for a in release.get("assets", [])):
        return release

    # 有些上游会把 latest 让给别的产物，回退到最近一个含 IPA 的 release
    for candidate in api_get(f"/repos/{upstream}/releases?per_page=30", token):
        if candidate.get("draft"):
            continue
        if any(a["name"].lower().endswith(".ipa") for a in candidate.get("assets", [])):
            return candidate
    return release


def read_upstreams() -> list[tuple[str, str, str]]:
    entries = []
    for line in UPSTREAMS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        pattern = parts[1].strip() if len(parts) > 1 else "*.ipa"
        ref = parts[2].strip() if len(parts) > 2 else "latest"
        entries.append((parts[0], pattern, ref))
    return entries


def build(repo: str, tag: str, token: str) -> dict:
    upstreams = read_upstreams()

    meta = {}
    for upstream, pattern, ref in upstreams:
        release = get_release(upstream, ref, token)
        for asset in release.get("assets", []):
            name = asset["name"]
            if name.lower().endswith(".ipa") and fnmatchcase(name, pattern):
                meta[name] = {
                    "repo": upstream,
                    "tag": release["tag_name"],
                    "published": (
                        asset.get("updated_at") or release.get("published_at") or ""
                    )[:10],
                }

    mirror = api_get(f"/repos/{repo}/releases/tags/{tag}", token)
    order = {up: i for i, (up, _, _) in enumerate(upstreams)}
    apps = []
    # 以镜像里实际存在的 asset 为准，保证页面不会列出下载不到的文件
    for asset in mirror.get("assets", []):
        name = asset["name"]
        if not name.lower().endswith(".ipa"):
            continue
        info = meta.get(name, {})
        apps.append(
            {
                "name": name,
                "repo": info.get("repo", ""),
                "tag": info.get("tag", ""),
                "size": asset["size"],
                "sha256": (asset.get("digest") or "").removeprefix("sha256:"),
                "published": info.get("published", ""),
                "url": f"https://github.com/{repo}/releases/latest/download/{name}",
            }
        )

    if not apps:
        raise SystemExit(f"错误: {repo} 的 {tag} release 里没有 .ipa，拒绝生成空清单")

    apps.sort(key=lambda a: (order.get(a["repo"], len(order)), a["name"]))

    unmatched = [a["name"] for a in apps if not a["repo"]]
    if unmatched:
        print(f"警告: 未能匹配上游元数据: {', '.join(unmatched)}", file=sys.stderr)

    return {
        "release": f"https://github.com/{repo}/releases/tag/{tag}",
        "release_updated": mirror.get("updated_at", ""),
        "apps": apps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args()

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("错误: 需要设置 GH_TOKEN 或 GITHUB_TOKEN")

    repo = os.environ.get("GITHUB_REPOSITORY", "LuomingXu/ipa")
    tag = os.environ.get("RELEASE_TAG", "latest")

    try:
        manifest = build(repo, tag, token)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"错误: GitHub API {exc.code} {exc.url}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"错误: 无法访问 GitHub API: {exc.reason}") from exc

    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    if args.dry_run:
        print(text, end="")
        return

    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {OUTPUT} ({len(manifest['apps'])} 个 IPA)")


if __name__ == "__main__":
    main()