"""inspect_zip 테스트 — 진짜 공시 대신, 구조만 같은 아주 작은 XBRL 묶음을 만들어 확인한다."""

import zipfile

from scripts.inspect_zip import inspect_zip

INSTANCE = """<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2021-03-24/ifrs-full" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">
 <xbrli:context id="c1"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
   <xbrldi:explicitMember dimension="ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis">ifrs-full:ConsolidatedMember</xbrldi:explicitMember>
 </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:context id="c0"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier></xbrli:entity>
   <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:unit id="KRW"><xbrli:measure>iso4217:KRW</xbrli:measure></xbrli:unit>
 <ifrs-full:Assets contextRef="c1" unitRef="KRW" decimals="-6">300000000</ifrs-full:Assets>
 <ifrs-full:CurrentAssets contextRef="c1" unitRef="KRW" decimals="-6">100000000</ifrs-full:CurrentAssets>
 <ifrs-full:NoncurrentAssets contextRef="c1" unitRef="KRW" decimals="-6">200000000</ifrs-full:NoncurrentAssets>
 <ifrs-full:DescriptionOfCommitments contextRef="c0">약정 설명</ifrs-full:DescriptionOfCommitments>
</xbrli:xbrl>"""

SCHEMA = """<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:link="http://www.xbrl.org/2003/linkbase"
  xmlns:xlink="http://www.w3.org/1999/xlink">
 <xsd:annotation><xsd:appinfo>
  <link:linkbaseRef xlink:href="http://dart.fss.or.kr/Resource/Taxonomy/x.xml"/>
  <link:linkbaseRef xlink:href="local_cal.xml"/>
 </xsd:appinfo></xsd:annotation>
 <xsd:import schemaLocation="http://www.xbrl.org/2003/xbrl-instance-2003-12-31.xsd"/>
 <xsd:element name="MyExtension"/>
</xsd:schema>"""

CAL = """<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
 <link:calculationLink xlink:role="http://x/role-D210000">
  <link:loc xlink:label="A" xlink:href="x.xsd#ifrs-full_Assets"/>
  <link:loc xlink:label="C" xlink:href="x.xsd#ifrs-full_CurrentAssets"/>
  <link:loc xlink:label="N" xlink:href="x.xsd#ifrs-full_NoncurrentAssets"/>
  <link:calculationArc xlink:from="A" xlink:to="C" weight="1"/>
  <link:calculationArc xlink:from="A" xlink:to="N" weight="1"/>
 </link:calculationLink>
</link:linkbase>"""


def test_inspect_small_package(tmp_path):
    path = tmp_path / "mini.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("e_2025-12-31.xbrl", INSTANCE)
        z.writestr("e_2025-12-31.xsd", SCHEMA)
        z.writestr("e_2025-12-31_cal.xml", CAL)
    r = inspect_zip(path)
    i = r["instance"]
    assert (i["facts"], i["numeric"], i["text"]) == (4, 3, 1)
    assert i["contexts_without_dimension"] == 1 and i["contexts_only_consolidated_separate_axis"] == 1
    assert i["numeric_only_cs_axis"] == 3 and dict(i["decimals"]) == {"-6": 3}
    s = r["schema"]
    assert s["extension_elements"] == 1
    assert dict(s["external_hosts"]) == {"dart.fss.or.kr": 1, "www.xbrl.org": 1}    # 로컬 파일(local_cal.xml)은 제외
    c = r["calculation"]
    assert (c["roles"], c["arcs"]) == (1, 2)
    assert c["example"][1] == "ifrs-full_Assets" and len(c["example"][2]) == 2
