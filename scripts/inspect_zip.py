"""
scripts/inspect_zip.py — 받아 둔 XBRL zip 안을 들여다보는 탐색 도구 [0-3, Arelle 없이 표준 라이브러리만 사용]

사용:
  python -m scripts.inspect_zip                       # data/raw/ 의 zip 전부
  python -m scripts.inspect_zip data/raw/xxx.zip

무엇을 보여 주나 (XBRL 묶음의 구성 요소별로)
  - instance(.xbrl)   : 숫자(fact) 개수, 숫자/글자 구분, 단위, 반올림 자릿수(decimals), 기간, 차원(축) 사용
  - schema(.xsd)      : 외부에서 가져오는 택소노미 주소 (0-4 에서 Arelle 이 내려받아야 하는 것), 회사 확장 계정 수
  - _cal.xml          : 계산 관계 (예: 자산 = 유동자산 + 비유동자산) 개수와 예시
  - _pre / _def / _lab : 표시 순서, 차원 정의, 계정 이름(한/영) 개수

왜 Arelle 이 아니라 직접 읽나?
  지금은 "파일이 어떻게 생겼는지"를 이해하는 단계라, 중간 해석 없이 원본 XML 을 그대로 본다.
  실제 검사(1단계~)는 Arelle 로 읽는다 — 택소노미까지 합쳐서 해석해 주기 때문.
"""

import collections
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from app.settings import get_settings

NS = {"xbrli": "http://www.xbrl.org/2003/instance", "link": "http://www.xbrl.org/2003/linkbase",
      "xbrldi": "http://xbrl.org/2006/xbrldi", "xsd": "http://www.w3.org/2001/XMLSchema"}
XLINK = "{http://www.w3.org/1999/xlink}"
CS_AXIS = "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"   # 연결/별도 구분 축


def _local(tag: str) -> str:
    return tag.split("}")[-1]


def _ns_tail(tag: str) -> str:
    return tag.split("}")[0].strip("{").rstrip("/").split("/")[-1] if "}" in tag else ""


def inspect_instance(root) -> dict:
    contexts = {}
    for c in root.findall("xbrli:context", NS):
        dims = [m.get("dimension") for m in c.iter() if _local(m.tag) in ("explicitMember", "typedMember")]
        p = c.find("xbrli:period", NS)
        inst = p.findtext("xbrli:instant", namespaces=NS)
        period = inst or f"{p.findtext('xbrli:startDate', namespaces=NS)}~{p.findtext('xbrli:endDate', namespaces=NS)}"
        contexts[c.get("id")] = (dims, period)
    facts = [e for e in root if e.get("contextRef")]
    numeric = [f for f in facts if f.get("unitRef")]
    only_cs = [f for f in numeric if contexts[f.get("contextRef")][0] == [CS_AXIS]]
    return {
        "contexts": len(contexts),
        "contexts_without_dimension": sum(1 for d, _ in contexts.values() if not d),
        "contexts_only_consolidated_separate_axis": sum(1 for d, _ in contexts.values() if d == [CS_AXIS]),
        "facts": len(facts), "numeric": len(numeric), "text": len(facts) - len(numeric),
        "numeric_only_cs_axis": len(only_cs),
        "units": [u.get("id") for u in root.findall("xbrli:unit", NS)],
        "decimals": collections.Counter(f.get("decimals") for f in numeric).most_common(),
        "namespaces": collections.Counter(_ns_tail(f.tag) for f in facts).most_common(),
        "periods": collections.Counter(p for _, p in contexts.values()).most_common(6),
    }


def inspect_schema(root) -> dict:
    refs = [e.get(XLINK + "href") for e in root.iter(f"{{{NS['link']}}}linkbaseRef")]
    imports = [e.get("schemaLocation") for e in root.iter(f"{{{NS['xsd']}}}import")]
    external = [u for u in refs + imports if u and u.startswith("http")]
    return {"extension_elements": len(root.findall("xsd:element", NS)),
            "role_types": len(list(root.iter(f"{{{NS['link']}}}roleType"))),
            "external_refs": external,
            "external_hosts": collections.Counter(u.split("/")[2] for u in external).most_common()}


def inspect_calculation(root) -> dict:
    links = root.findall("link:calculationLink", NS)
    example = None
    for link in links:
        locs = {lo.get(XLINK + "label"): lo.get(XLINK + "href").split("#")[-1] for lo in link.findall("link:loc", NS)}
        children = collections.defaultdict(list)
        for a in link.findall("link:calculationArc", NS):
            children[locs[a.get(XLINK + "from")]].append(f"{locs[a.get(XLINK + 'to')]} ×{a.get('weight')}")
        if example is None and children:
            parent = next(iter(children))
            example = (link.get(XLINK + "role").split("/")[-1], parent, children[parent])
    return {"roles": len(links), "arcs": sum(len(l.findall("link:calculationArc", NS)) for l in links),
            "example": example}


def inspect_zip(path: Path) -> dict:
    out = {"zip": path.name}
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            root = ET.fromstring(z.read(name))
            if name.endswith(".xbrl"):
                out["instance"] = inspect_instance(root)
            elif name.endswith(".xsd"):
                out["schema"] = inspect_schema(root)
            elif name.endswith("_cal.xml"):
                out["calculation"] = inspect_calculation(root)
            elif name.endswith(("_pre.xml", "_def.xml")):
                kind = "presentation" if name.endswith("_pre.xml") else "definition"
                out[kind] = {"roles": len([e for e in root if _local(e.tag).endswith("Link")])}
            elif "_lab-" in name:
                out[name.split("_lab-")[1].replace(".xml", "") + "_labels"] = len(list(root.iter(f"{{{NS['link']}}}label")))
    return out


def report(r: dict) -> str:
    i, s, c = r["instance"], r["schema"], r["calculation"]
    lines = [f"== {r['zip']}",
             "[instance .xbrl] 실제 숫자·글자가 들어 있는 파일",
             f"  fact(값) {i['facts']:,}개 = 숫자 {i['numeric']:,} + 글자 {i['text']:,}",
             f"  context(기간+차원 조합) {i['contexts']:,}개 — 차원 없음 {i['contexts_without_dimension']}개, "
             f"'연결/별도' 축 하나만 {i['contexts_only_consolidated_separate_axis']}개",
             f"  '연결/별도' 축 하나만 붙은 숫자(=재무제표 본문 후보) {i['numeric_only_cs_axis']:,}개",
             f"  단위 {i['units']}", f"  decimals(반올림 자릿수) {i['decimals']}",
             f"  계정 출처 {i['namespaces']}", f"  많은 기간 {i['periods']}",
             "[schema .xsd] 이 공시가 쓰는 계정 목록(회사 확장분)과 외부 택소노미 연결",
             f"  회사 확장 계정 {s['extension_elements']}개, 역할(표·주석 단위) {s['role_types']}개",
             f"  외부 참조 {len(s['external_refs'])}개 — 호스트 {s['external_hosts']}",
             "[_cal.xml] 계산 관계: 합계 = 구성요소의 합",
             f"  역할 {c['roles']}개, 관계 {c['arcs']}개",
             f"  예) [{c['example'][0]}] {c['example'][1]} = " + " + ".join(c['example'][2][:3])
             + (" …" if len(c['example'][2]) > 3 else "") if c["example"] else "  (예시 없음)",
             f"[_pre.xml] 표시 순서 역할 {r.get('presentation', {}).get('roles')}개 · "
             f"[_def.xml] 차원 정의 역할 {r.get('definition', {}).get('roles')}개 · "
             f"[_lab] 이름 ko {r.get('ko_labels')}개 / en {r.get('en_labels')}개"]
    return "\n".join(lines)


def main(argv=None) -> int:
    args = (argv if argv is not None else sys.argv[1:])
    paths = [Path(a) for a in args] or sorted(get_settings().raw_dir.glob("*.zip"))
    if not paths:
        print("data/raw/ 에 zip 이 없습니다. 먼저 python -m scripts.fetch 005930")
        return 1
    for p in paths:
        print(report(inspect_zip(p)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
