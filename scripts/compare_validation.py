"""U1: 기존 검증(Arelle 표준 계산 검증) 대비 우리 규칙의 '추가 효용'을 실제 정정공시로 잰다.

    python -m scripts.arelle_validate <zip> output/u1/<이름>.json   # 공시마다 (원본·정정본)
    python -m scripts.compare_validation

물음 세 가지:
 1) 회사가 정정으로 실제 고친 칸을, 원본 단계에서 누가 짚었나 (Arelle / 우리 / 둘 다 / 아무도)
 2) 경보 중 정정 후 사라진 비율 (= 회사가 실제로 고친 곳을 짚은 경보) — 남는 경보는 '무시된 경보'
 3) DART 제출을 통과한 공시에도 Arelle 계산 불일치가 얼마나 남아 있나 (= 기존 검증만으로는 거르지 않는 것)
"""

from __future__ import annotations

import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from app.engine.checks import run
from app.evaluation.diff import diff
from app.rules.loader import load_catalog
from app.sources import fact_store
from app.sources.presentation import LINK, XL, _qname

U1 = Path("output/u1")
UNPARSED = Counter()     # 계정·Context 를 읽지 못해 집계에서 빠진 Arelle 경보 — 0 이 아니면 결과에 함께 찍는다 (E21: 400자 자르기 버그)
BODY = re.compile(r"role-D[1-7]\d")
MSG = re.compile(r"from (\S+) in link role (\S+) .*context (\S+) unit")


def calc_children(zip_path: Path) -> dict[tuple[str, str], set[str]]:
    """(role, 합계 계정) → 구성 계정들 — 계산 링크베이스에서."""
    out: dict[tuple[str, str], set[str]] = {}
    with zipfile.ZipFile(zip_path) as z:
        name = next((n for n in z.namelist() if n.endswith("_cal.xml")), None)
        if not name:
            return out
        for lk in ElementTree.fromstring(z.read(name)).iter(LINK + "calculationLink"):
            role = lk.get(XL + "role")
            locs = {l.get(XL + "label"): _qname(l.get(XL + "href")) for l in lk.iter(LINK + "loc")}
            for a in lk.iter(LINK + "calculationArc"):
                out.setdefault((role, locs[a.get(XL + "from")]), set()).add(locs[a.get(XL + "to")])
    return out


def arelle_alerts(zip_path: Path) -> tuple[set[tuple[str, str, str]], set[tuple[str, str]]] | None:
    """(경보 묶음 {(role, 합계, context)}, 경보가 걸친 칸 {(context, 계정)}) — Arelle 결과 파일이 없으면 None."""
    f = U1 / f"{zip_path.stem}.json"
    if not f.exists():
        return None
    kids = calc_children(zip_path)
    alerts, cells = set(), set()
    for m in json.loads(f.read_text(encoding="utf-8"))["calc"]:
        hit = MSG.search(m["msg"])
        if not hit:
            UNPARSED[str(m.get("code"))] += 1
            continue
        total, role, ctx = hit.groups()
        alerts.add((role, total, ctx))
        cells |= {(ctx, c) for c in {total} | kids.get((role, total), set())}
    return alerts, cells


def ours(report, status="불일치") -> set[tuple[str, str]]:
    return {(e.context_id, e.concept) for r in report.results if r.status == status for e in r.evidence}


def main() -> int:
    catalog = load_catalog()
    versions: dict[str, list[Path]] = {}
    for p in sorted(Path("data/facts/versions").glob("*.facts.json")):
        versions.setdefault(p.name.split("_")[0], []).append(p)
    priors = {p.name.split("_")[0]: p for p in Path("data/facts").glob("*_2024_*.facts.json")}
    zips = {p.stem: p for p in Path("data/raw").rglob("*.zip")}

    kinds, tot = Counter(), Counter()
    print(f"{'회사':10} {'고친 칸':>6} {'Arelle 짚음':>10} {'우리 짚음':>8} {'둘 다':>5} | "
          f"{'Arelle 경보 원본→정정':>18} {'사라짐':>5} | {'우리 경보 원본→정정':>16} {'사라짐':>5}")
    for code, paths in sorted(versions.items()):
        if len(paths) < 2:
            continue
        o_path, f_path = paths[0], paths[-1]
        orig, final = fact_store.load(o_path).factset, fact_store.load(f_path).factset
        oz, fz = zips.get(o_path.name.split(".")[0]), zips.get(f_path.name.split(".")[0])
        ao, af = (arelle_alerts(oz) if oz else None), (arelle_alerts(fz) if fz else None)
        if ao is None or af is None:
            print(f"{orig.filing.corp_name:10} Arelle 결과 없음 — 건너뜀")
            continue
        prior = fact_store.load(priors[code]).factset if code in priors else None
        ro, rf = run(catalog, orig, prior=prior), run(catalog, final, prior=prior)
        mine = ours(ro)
        changes = [c for c in diff(orig, final) if c.context_id]
        a_hit = m_hit = both = 0
        for c in changes:
            k = (c.context_id, c.concept)
            a, m = k in ao[1], k in mine
            a_hit, m_hit, both = a_hit + a, m_hit + m, both + (a and m)
            kinds[(c.kind, "칸")] += 1
            kinds[(c.kind, "Arelle")] += a
            kinds[(c.kind, "우리")] += m
        key = lambda r: (r.rule_id, r.equation, r.scope, r.period_end)
        fixed_ours = len({key(r) for r in ro.findings} - {key(r) for r in rf.findings})
        fixed_arelle = len(ao[0] - af[0])
        body_a = sum(1 for r, _, _ in af[0] if BODY.search(r))
        print(f"{orig.filing.corp_name:10} {len(changes):6} {a_hit:10} {m_hit:8} {both:5} | "
              f"{len(ao[0]):8} → {len(af[0]):<7} {fixed_arelle:5} | {len(ro.findings):7} → {len(rf.findings):<6} {fixed_ours:5}"
              f"   (정정본 Arelle 경보 중 본문 {body_a})")
        tot.update({"칸": len(changes), "A": a_hit, "M": m_hit, "B": both, "A경보": len(ao[0]), "A정정": len(af[0]),
                    "A사라짐": fixed_arelle, "M경보": len(ro.findings), "M정정": len(rf.findings), "M사라짐": fixed_ours,
                    "A본문": body_a, "회사": 1, "A남은회사": bool(af[0])})
    print(f"\n합계 {tot['회사']}개사: 정정으로 고친 칸 {tot['칸']} · Arelle 이 원본에서 짚음 {tot['A']} · 우리 {tot['M']} · 둘 다 {tot['B']}"
          f" · 우리만 {tot['M'] - tot['B']} · Arelle 만 {tot['A'] - tot['B']}")
    print(f"경보 → 정정 후 사라짐: Arelle {tot['A경보']} → {tot['A사라짐']} ({tot['A사라짐'] / max(tot['A경보'], 1):.0%}),"
          f" 우리 {tot['M경보']} → {tot['M사라짐']} ({tot['M사라짐'] / max(tot['M경보'], 1):.0%})")
    print(f"DART 제출·정정을 마친 최종본에도 Arelle 계산 불일치가 남은 회사 {tot['A남은회사']}/{tot['회사']}곳,"
          f" 경보 {tot['A정정']}건 (그중 재무제표 본문 {tot['A본문']})")
    print(f"Arelle 계산 경보 중 해석 못 해 집계에서 뺀 것: {sum(UNPARSED.values())}건 {dict(UNPARSED)}")
    print("\n[고친 칸 종류별]  종류: 칸 · Arelle 짚음 · 우리 짚음")
    for k in sorted({k for k, _ in kinds}, key=lambda k: -kinds[(k, "칸")]):
        print(f"  {k:8} {kinds[(k, '칸')]:5} · {kinds[(k, 'Arelle')]:4} · {kinds[(k, '우리')]:4}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
