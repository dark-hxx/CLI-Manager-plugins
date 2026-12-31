"""Render the two signed directories as one static page. The page and the desktop read the same data."""
import argparse
from html import escape
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from store import public_key, require, verify_index
from validation import TARGETS, precedence

SYSTEMS = {"universal": "全平台", "windows-x64": "Windows", "darwin-arm64": "macOS（Apple 芯片）",
           "darwin-x64": "macOS（Intel）"}
KINDS = {"resource": "主题与资源", "declarative": "声明式", "native": "原生程序"}
STYLE = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#1b1e21);--ink:light-dark(#111,#eee);--sub:light-dark(#555,#aab2b8);
--line:light-dark(#d5dbe0,#3a4147);--head:light-dark(#e9edf0,#16191c)}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
header,main{padding:28px max(16px,calc((100% - 960px)/2))}header{background:var(--head)}
h1{font-size:32px;line-height:1.2;margin:0 0 8px}h2{font-size:22px;margin:28px 0 4px}h3{font-size:18px;margin:0}
p{margin:4px 0;max-width:44em}small,.sub{color:var(--sub);font-size:14px}a{color:inherit}
input{width:100%;max-width:420px;min-height:44px;margin-top:14px;padding:8px 12px;font:inherit;color:inherit;
background:var(--bg);border:1px solid var(--line)}
article{padding:16px 0;border-top:1px solid var(--line);overflow-wrap:anywhere}article[hidden]{display:none}
"""
SCRIPT = """{const q=document.getElementById('q'),all=[...document.querySelectorAll('article')];
q.addEventListener('input',()=>{const w=q.value.toLowerCase().split(/\\s+/).filter(Boolean);
for(const a of all){const t=a.textContent.toLowerCase();a.hidden=!w.every(x=>t.includes(x))}})}"""


def plugins(doc):
    """One row per plugin: its newest version, with a download for each system."""
    banned = {(r["id"], r["version"]) for r in doc["revoked"]}
    rows = {}
    for entry in doc["entries"]:
        m = entry["manifest"]
        if (m["id"], m["version"]) in banned or (m["target"] != "universal" and m["target"] not in TARGETS):
            continue
        rows.setdefault(m["id"], []).append(entry)
    for name in sorted(rows):
        top = max(precedence(e["manifest"]["version"]) for e in rows[name])
        yield [e for e in rows[name] if precedence(e["manifest"]["version"]) == top]


def text(m, key):
    return m.get("meta", {}).get("locales", {}).get("zh-CN", {}).get(key) or m.get(key, "")


def article(entries, store):
    m = entries[0]["manifest"]
    repo = entries[0].get("repository", store)
    links = []
    for e in entries:
        url = f"https://github.com/{repo}/releases/download/{e['tag']}/{e['asset']}"
        links.append(f'<a href="{escape(url)}">{escape(SYSTEMS[e["manifest"]["target"]])}</a>')
    author = m.get("meta", {}).get("author") or repo.split("/")[0]
    return (f"<article><h3>{escape(text(m, 'name'))}</h3><p>{escape(text(m, 'description'))}</p>"
            f'<p class="sub">{escape(author)} · v{escape(m["version"])} · {KINDS[m["type"]]} · '
            f'<a href="https://github.com/{escape(repo)}">{escape(repo)}</a></p>'
            f'<p class="sub">下载：{" · ".join(links)}</p><small>{escape(m["id"])}</small></article>')


def page(official, community, store):
    parts = []
    for title, hint, doc in (("官方插件", "由 CLI-Manager 维护和发布。", official),
                             ("社区插件", "由作者自己发布，源码未经我们审核。安装前请确认你信任作者。", community)):
        rows = [article(e, store) for e in plugins(doc)] if doc else []
        parts.append(f"<section><h2>{title}</h2><p class=\"sub\">{hint}</p>{''.join(rows) or '<p>暂无</p>'}</section>")
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>CLI-Manager 插件市场</title>'
            f"<style>{STYLE}</style></head><body><header><h1>CLI-Manager 插件市场</h1>"
            "<p>在桌面程序的「设置 → 插件 → 插件市场」里可以直接安装和更新。</p>"
            '<input id="q" type="search" placeholder="搜索插件" aria-label="搜索插件"></header>'
            f"<main>{''.join(parts)}</main><script>{SCRIPT}</script></body></html>")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official", type=Path, required=True)
    parser.add_argument("--community", type=Path, required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    docs = [verify_index(path.read_bytes(), public_key(name), name) if path.exists() else None
            for name, path in (("official", args.official), ("community", args.community))]
    require(any(docs), "neither directory is published yet")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "index.html").write_text(page(*docs, args.repository), encoding="utf8")


if __name__ == "__main__":
    main()
