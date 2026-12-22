"""Generate the readable role cards, per-line workflow files and the registry summary from agents.json.

    C:\\ProgramData\\miniconda3\\python.exe -I -B 00_Platform/07_System_Configuration/configure.py

Every generated file starts with a notice: edit agents.json, then rerun this script."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '06_Python_Workers'))
from common import ROOT, LINES, registry, expand, validate_registry, DEFAULT_SETTINGS, write_json  # noqa: E402

NOTICE = '<!-- 本文件由 00_Platform/07_System_Configuration/configure.py 根据 agents.json 生成。修改角色请改 agents.json 后重新运行。 -->'
EXEC = {'claude': 'Claude Code', 'codex': 'Codex', 'cross': '随制作方决定', 'local': '本机程序'}
KIND = {'work': '制作', 'review': '审查', 'package': '本机汇总', 'fetch': '本机下载', 'gate': '人工关卡'}


def role_steps(reg, role_id):
    rows = []
    for k in LINES:
        steps = expand(k, reg, DEFAULT_SETTINGS)
        by_id = {s['id']: s for s in steps}
        for s in steps:
            if s.get('role') != role_id:
                continue
            ins = '、'.join(by_id[i]['title'] for i in s['inputs']) or '—'
            outs = '<br>'.join(o['path'] for o in s['outputs']) or '—'
            rv = f'默认由 {EXEC[s["solo"]]} 单独完成，不交叉验证' if s.get('solo') else ''
            if s['kind'] == 'review':
                rv = '审查：' + '、'.join(by_id[i]['title'] for i in s['reviews']) + '<br>可退回：' + \
                     '、'.join(by_id[i]['title'] for i in s['rework']) + f'<br>最多 {s["max_rounds"]} 轮'
            rows.append(f'| {reg["lines"][k]["name"]} | {s["index"] + 1}. {s["title"]}（`{s["id"]}`） | {KIND[s["kind"]]} | {ins} | {outs} | {rv or "—"} |')
    return rows


def card(reg, r):
    group = reg['groups'][r['group']]
    lines = [NOTICE, '', f'# {r["id"]} · {r["name"]}（{r["en"]}）', '',
             f'- 所属：{group}', f'- 默认执行方：{EXEC[r["executor"]]}{"，不交叉验证" if r.get("cross") == "off" else ""}（可在工作台「角色团队」更改）',
             f'- 联网：{"是" if r.get("network") else "否"} · GPU：{"占用 GPU 槽" if r.get("gpu") else "否"} · 单步超时：{r.get("timeout", reg["limits"]["default_timeout"])} 秒',
             f'- 参考的开源设计：{"、".join(r.get("refs", [])) or "—"}', '',
             '## 使命', '', r['mission'], '', '## 职责', ''] + [f'- {d}' for d in r.get('duties', [])] + \
            ['', '## 禁止', ''] + [f'- {d}' for d in r.get('forbidden', [])] + \
            ['', '## 在流水线中的位置', '', '| 流水线 | 步骤 | 类型 | 读取 | 产出（{run} 为运行编号） | 审查与返工 |', '|---|---|---|---|---|---|']
    rows = role_steps(reg, r['id'])
    lines += rows or ['| — | 由引擎直接执行（见 AI_Studio.md） | — | — | — | — |']
    lines += ['', '## 通用规则', ''] + [f'- {x}' for x in reg['rules']] + \
             ['', '每一步结束必须写步骤报告（制作）或审查结论（审查）到 `10_Quality_Control/{run}/steps|verdicts/<步骤>.json`，格式见 AI_Studio.md 第 6 节。', '']
    return '\n'.join(lines)


def yaml_scalar(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    reg = registry()
    validate_registry(reg)
    shared_dir = ROOT / '05_Management/01_Agent_Registry/roles'
    shared_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for r in reg['roles']:
        if r['group'] in ('shared', 'business'):
            target = shared_dir / f'{r["id"]}.md'
        else:
            target = ROOT / reg['lines'][r['group']]['department'] / '00_Management/01_Agent_Roles' / f'{r["id"]}.md'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(card(reg, r), encoding='utf-8')
        written.append(target)
    for k in LINES:
        spec = reg['lines'][k]
        steps = expand(k, reg, DEFAULT_SETTINGS)
        flow = dict(notice='由 configure.py 根据 agents.json 生成，请勿手改', line=k, name=spec['name'], chief=spec['chief'],
                    product=spec['product'], product_steps=spec['product_steps'], gates=reg['human_gates'],
                    steps=[dict(index=s['index'] + 1, id=s['id'], title=s['title'], kind=s['kind'], role=s.get('role'),
                                gate=s.get('gate'), inputs=s['inputs'], outputs=[o['path'] for o in s['outputs']],
                                reviews=s.get('reviews'), rework=s.get('rework'), max_rounds=s.get('max_rounds'), solo=s.get('solo'))
                           for s in steps])
        target = ROOT / spec['department'] / '00_Management/02_Workflows/workflow.json'
        write_json(target, flow)
        written.append(target)
    out = ['# 由 configure.py 根据 00_Platform/07_System_Configuration/agents.json 生成，请勿手改。',
           f'version: {yaml_scalar(reg["version"])}', f'owner: {yaml_scalar(reg["owner"])}', 'roles:']
    for r in reg['roles']:
        out += [f'  - id: {r["id"]}', f'    name: {yaml_scalar(r["name"])}', f'    en: {yaml_scalar(r["en"])}',
                f'    group: {r["group"]}', f'    executor: {r["executor"]}',
                f'    network: {yaml_scalar(bool(r.get("network")))}', f'    gpu: {yaml_scalar(bool(r.get("gpu")))}',
                '    refs: [' + ', '.join(yaml_scalar(x) for x in r.get('refs', [])) + ']',
                '    steps: [' + ', '.join(yaml_scalar(f'{k}.{s["id"]}') for k in LINES for s in expand(k, reg) if s.get('role') == r['id']) + ']']
    target = ROOT / '05_Management/01_Agent_Registry/agents.yaml'
    target.write_text('\n'.join(out) + '\n', encoding='utf-8')
    written.append(target)
    print(f'已生成 {len(written)} 个文件')


if __name__ == '__main__':
    main()
