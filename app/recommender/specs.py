"""표 종류별 설정 (8-1) — 추천기의 구조·코드·모델·후보 수·다수결·검사는 모든 표에 같고, 표마다 다른 것만 여기 모은다.

표마다 다른 것: 표 이름 · 열의 축 · 검색 가산 단어 · 지침서의 '표 설명' 네 군데(표 이름, 행 판단 기준, 열 축, 확장 예시) · 결과 폴더
지침서 공통부(입력 설명·확신 기준·출력·금지)는 글자 그대로 같다 — 유형자산 지침서(7-3.v3)를 틀로 바꾼 것이고,
유형자산을 채우면 7-3.v3 와 글자 하나까지 같다 (tests/test_specs.py 가 검사 → 7-3 저장 응답이 그대로 맞물림).

충당부채 표 설명은 **결과를 보기 전에 한 번 쓰고 고정** (8-1). 개발용 결과는 버그 확인용으로만 보고 고치지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

TEMPLATE = '너는 한국 DART 사업보고서의 XBRL 태깅을 돕는 \'후보 선택자\'다. 역할은 하나뿐이다:\n주석의 {name}에서 각 행 라벨에 맞는 요소(concept)와 각 열 라벨 조각에 맞는 구성원(member)을, 주어진 후보 중에서 고른다.\n\n[입력] JSON 하나\n- table: 회사, 연결/별도, 표 이름\n- rows: 행마다 id, 라벨, 기간 유형(instant=시점 잔액, duration=기간 중 변동), 예시 금액, candidates\n- parts: 열 라벨 조각마다 id, 라벨, 이 조각이 쓰인 열 라벨 예시, candidates\n- candidates: id(C1~C10), qname(택소노미 요소 이름), names(여러 회사가 이 요소에 붙인 한국어 이름들)\n- 후보 순서는 글자가 비슷한 순서일 뿐이다. 1번이 정답이라는 뜻이 아니다.\n\n[판단 기준]\n{row_guide}\n{col_guide}\n- 확장 필요: 어느 후보도 의미가 맞지 않으면 choice 를 "EXTENSION" 으로 한다. 회사 고유의 항목(표준 택소노미에 없는 {ext_example})은 회사가 확장요소·확장구성원을 만들어야 하는 칸이다.\n  글자가 조금 비슷하다는 이유로 뜻이 다른 후보를 억지로 고르지 않는다.\n- confidence: high = 뜻이 분명히 일치하고 그만큼 맞는 다른 후보가 없음 / medium = 그럴듯하지만 뜻이 겹치는 다른 후보도 있음 / low = 근거가 약함(라벨이 모호하거나 비어 있음 포함)\n  후보 중 뜻이 겹치는 것이 둘 이상이면(예: 더 넓은 요소와 더 좁은 요소가 같이 있을 때) high 가 아니라 medium 으로 한다. 사람이 그 칸을 다시 보게 하기 위해서다.\n\n[출력] 정해진 JSON 형식만. rows 와 parts 의 모든 id 에 대해 한 번씩, 빠짐없이.\n- choice: 그 행·조각의 후보 id(예: "C3") 또는 "EXTENSION"\n- reason: 한국어 한 문장\n\n[금지]\n- 후보 id 가 아닌 값(요소 이름을 직접 쓰기, 다른 행의 후보 id)을 쓰지 않는다\n- 금액을 바꾸거나 계산하지 않는다. 입력에 없는 회사 정보를 지어내지 않는다\n'


@dataclass(frozen=True)
class TableSpec:
    key: str
    name: str                  # 표 이름 (지침서·AI 입력에 들어감)
    axis: str                  # 이 표를 찾는 열 축
    context_word: str          # 검색 가산 단어 — 요소 이름에 이 단어가 있으면 +CONTEXT_BONUS (7-2 와 같은 값)
    row_guide: str
    col_guide: str
    ext_example: str
    prompt_version: str
    out: Path
    other_asset_check: bool    # R2 '다른 자산 요소' 검사 (유형자산 전용 규칙)
    trust_high: bool = True    # AI 확신 high 를 자동 통과시키나 — 개발용에서 'high 인데 틀린 비율'을 재서 낮을 때만 True (8-1)

    @property
    def system_prompt(self) -> str:
        return TEMPLATE.format(name=self.name, row_guide=self.row_guide, col_guide=self.col_guide,
                               ext_example=self.ext_example)


PPE = TableSpec(
    key="ppe", name="유형자산 변동표", axis="ifrs-full:ClassesOfPropertyPlantAndEquipmentAxis",
    context_word="PropertyPlantAndEquipment",
    row_guide='- 행: 이 행이 유형자산의 무엇인지(기초·기말 잔액, 취득, 처분, 감가상각, 손상, 대체, 환율변동, 사업결합, 정부보조금 등) 의미로 고른다.\n  유형자산 변동표이므로 유형자산(PropertyPlantAndEquipment) 변동·잔액 요소를 고른다. 현금흐름표 요소(PurchaseOf…, ProceedsFrom… 등)는 변동표 행의 답이 아니다.\n  기초·기말 잔액 행은 기간 유형이 instant 이고, 기초와 기말은 날짜로 구분되므로 같은 잔액 요소일 수 있다.',
    col_guide='- 열 조각: 축이 두 가지다. ① 유형자산 종류(토지, 건물, 기계장치, 건설중인자산 …) ② 장부금액 구분(취득원가=총장부금액, 감가상각누계액, 손상차손누계액, 정부보조금 …).\n  조각이 어느 축인지 먼저 보고 그 축의 구성원을 고른다.',
    ext_example="자산 종류나 변동 사유", prompt_version="7-3.v3", out=Path("output/recommender"), other_asset_check=True,
    trust_high=True)           # 개발용 high 오답 1% (231칸 중 2, E19)

# 8-1: 결과를 보기 전에 쓴 충당부채 표 설명 (K-IFRS 1037 충당부채 변동 공시의 일반적인 항목). 이후 고치지 않음
PROVISIONS = TableSpec(
    key="provisions", name="충당부채 변동표", axis="ifrs-full:ClassesOfProvisionsAxis",
    context_word="Provision",
    row_guide=("- 행: 이 행이 충당부채의 무엇인지(기초·기말 잔액, 전입(추가 설정), 사용, 환입(미사용 금액 환입), 할인 효과로 인한 증가, 환율변동, 사업결합, 대체 등) 의미로 고른다.\n"
               "  충당부채 변동표이므로 충당부채(Provisions·OtherProvisions) 변동·잔액 요소를 고른다. 손익계산서·현금흐름표 요소는 변동표 행의 답이 아니다.\n"
               "  기초·기말 잔액 행은 기간 유형이 instant 이고, 기초와 기말은 날짜로 구분되므로 같은 잔액 요소일 수 있다."),
    col_guide=("- 열 조각: 대개 충당부채 종류(제품보증, 판매보증, 하자보수, 복구, 소송, 손실부담계약, 구조조정 …)다.\n"
               "  조각이 뜻하는 종류의 구성원을 고른다."),
    ext_example="충당부채 종류나 변동 사유", prompt_version="8-1.v1", out=Path("output/recommender/provisions"),
    other_asset_check=False,
    trust_high=False)          # 개발용 high 오답 40% (15칸 중 6, E23) → 확신을 믿을 근거 없음 → AI 판단은 전부 사람이 본다

SPECS = {s.key: s for s in (PPE, PROVISIONS)}
