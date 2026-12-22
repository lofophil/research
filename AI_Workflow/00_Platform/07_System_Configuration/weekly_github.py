"""Weekly watch of the GitHub projects the role design is based on (agents.json → references).

Writes a dated report to 05_Management/04_Quality_Standards/github_weekly/. Never installs, edits roles or publishes.
Public GitHub API without a token: 60 requests per hour is enough for the ~20 watched repositories."""
import sys, json, time, urllib.request, urllib.error
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '06_Python_Workers'))
from common import ROOT, registry, write_json  # noqa: E402

OUT = ROOT / '05_Management/04_Quality_Standards/github_weekly'
API = 'https://api.github.com/repos/'


def fetch(repo):
    req = urllib.request.Request(API + repo, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'ai-workflow-weekly'})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.load(r)
    return dict(repo=d['full_name'], stars=d['stargazers_count'], pushed=d['pushed_at'], archived=d['archived'],
                license=(d.get('license') or {}).get('spdx_id'), description=d.get('description') or '')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    OUT.mkdir(parents=True, exist_ok=True)
    reg = registry()
    previous = sorted(OUT.glob('*.json'))
    old = {r['repo'].lower(): r for r in json.loads(previous[-1].read_text(encoding='utf-8'))['repos']} if previous else {}
    users = {}
    for r in reg['roles']:
        for ref in r.get('refs', []):
            users.setdefault(ref.lower(), []).append(r['id'])
    rows, errors = [], []
    for ref in reg['references']:
        try:
            d = fetch(ref['repo'])
        except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as e:
            errors.append(dict(repo=ref['repo'], error=type(e).__name__ + ': ' + str(e)[:120]))
            continue
        prev = old.get(d['repo'].lower())
        d['delta'] = d['stars'] - prev['stars'] if prev else None
        d['roles'] = users.get(ref['repo'].lower(), [])
        d['use'] = ref['use']
        rows.append(d)
        time.sleep(0.5)
    stamp = datetime.now().astimezone()
    name = stamp.strftime('%Y-%m-%d')
    write_json(OUT / f'{name}.json', dict(time=stamp.isoformat(timespec='seconds'), repos=rows, errors=errors))
    lines = [f'# GitHub 参考项目周报 · {name}', '',
             '只做观察：活跃度、Star 变化、许可与是否归档。是否调整角色由 Phil 决定，改动在 agents.json 中完成并重新运行 configure.py。', '',
             '| 仓库 | Star | 一周变化 | 最近提交 | 许可 | 对应角色 | 借鉴内容 |', '|---|---|---|---|---|---|---|']
    for d in sorted(rows, key=lambda x: -x['stars']):
        flag = '（已归档）' if d['archived'] else ''
        delta = '—' if d['delta'] is None else f'{d["delta"]:+d}'
        lines.append(f'| {d["repo"]}{flag} | {d["stars"]} | {delta} | {d["pushed"][:10]} | {d["license"] or "—"} | {"、".join(d["roles"]) or "—"} | {d["use"]} |')
    if errors:
        lines += ['', '## 检索失败', ''] + [f'- {e["repo"]}：{e["error"]}' for e in errors]
    stale = [d['repo'] for d in rows if d['archived'] or d['pushed'][:4] < str(stamp.year - 1)]
    lines += ['', '## 需要关注', ''] + ([f'- {x}：已归档或一年以上无提交，考虑替换参考来源' for x in stale] or ['- 无'])
    (OUT / f'{name}.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'{name}: {len(rows)} 个仓库，{len(errors)} 个失败')


if __name__ == '__main__':
    main()
