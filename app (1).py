import os
import json
import re
import requests
import pandas as pd
import streamlit as st
from PIL import Image
from google import genai
from google.genai import types

st.set_page_config(page_title="메이플 스펙업 효율 결론 AI", layout="wide", initial_sidebar_state="expanded")

NEXON_API_KEY = st.secrets.get("NEXON_API_KEY", os.environ.get("NEXON_API_KEY", ""))
GEMINI_API_KEY = st.secrets.get("GEMINI_API_KEY", os.environ.get("GEMINI_API_KEY", ""))
NEXON_BASE_URL = "https://open.api.nexon.com/maplestory/v1"

st.markdown("""
<style>
.maple-card {
    background-color: #1a1b1e;
    border: 1px solid #3a3a3e;
    border-radius: 10px;
    padding: 16px 20px;
    margin-bottom: 14px;
    text-align: center;
    color: #ffffff;
}
.maple-card-title {
    font-size: 17px;
    font-weight: 700;
    color: #f5d665;
    padding-bottom: 8px;
    border-bottom: 1px solid #444;
    margin-bottom: 8px;
}
.maple-card-mid {
    font-size: 14px;
    color: #d4d4d8;
    padding-bottom: 8px;
    border-bottom: 1px solid #444;
    margin-bottom: 8px;
}
.maple-card-eff {
    font-size: 16px;
    font-weight: 700;
    color: #ff9c42;
}
.maple-card-sub {
    font-size: 12px;
    color: #9ca3af;
    margin-top: 6px;
}
.spec-box {
    background-color: #1f2024;
    border: 1px solid #33353b;
    border-radius: 8px;
    padding: 12px;
    margin-bottom: 8px;
    color: #e5e7eb;
    font-size: 13px;
}
</style>
""", unsafe_allow_html=True)

def get_benchmark(tier: float):
    if tier < 4.5:
        return "앱솔/카루타 17성, 윗잠 에픽-유니크 15%, 에디 공10, 여명 0-1셋"
    elif tier < 6.0:
        return "아케인/카루타 17-18성, 윗잠 레전 15-21%, 에디 공10, 여명 1-2셋"
    elif tier < 7.0:
        return "에테르넬 17-18성(또는 카루22/아케인18), 윗잠 21%, 에디 에픽 공10-11%, 칠흑 1-2셋"
    elif tier < 8.0:
        return "에테르넬 18-21성, 윗잠 27%, 에디 2줄, 칠흑 3-4셋(21-22성 진입)"
    elif tier < 9.0:
        return "에테르넬 22성 위주, 윗잠 30%, 에디 레전 2줄, 칠흑 5-7셋(22성)"
    elif tier < 10.5:
        return "에테르넬 풀 22성+, 윗잠 30-33%, 에디 레전 2줄+, 칠흑 7-9셋(미트라/마도서/거공/몽벨 등 22성)"
    elif tier < 12.5:
        return "에테르넬 22-23성, 윗잠 33-36%, 에디 3줄(이탈), 칠흑 풀 22-23성"
    else:
        return "에테르넬 23성 다수, 윗잠 이탈/쌍드/보보공 종결, 에디 종결급, 칠흑 풀 23성"

TIER_LIST = [round(3.0 + 0.5 * i, 1) for i in range(25)]

@st.cache_data(ttl=600)
def get_ocid(character_name: str, api_key: str):
    headers = {"x-nxopen-api-key": api_key}
    res = requests.get(f"{NEXON_BASE_URL}/id", headers=headers, params={"character_name": character_name}, timeout=10)
    if res.status_code != 200:
        return None
    return res.json().get("ocid")

@st.cache_data(ttl=600)
def get_full_character_data(ocid: str, api_key: str):
    headers = {"x-nxopen-api-key": api_key}
    def fetch(endpoint):
        r = requests.get(f"{NEXON_BASE_URL}/character/{endpoint}", headers=headers, params={"ocid": ocid}, timeout=10)
        return r.json() if r.status_code == 200 else {}
    return {
        "basic": fetch("basic"),
        "stat": fetch("stat"),
        "equip": fetch("item-equipment"),
        "symbol": fetch("symbol-equipment"),
        "hexa": fetch("hexamatrix"),
        "ability": fetch("ability"),
        "hyper": fetch("hyper-stat"),
    }

def parse_item_screenshots(uploaded_files, api_key: str):
    client = genai.Client(api_key=api_key)
    results = []
    prompt = """
    이 이미지는 메이플스토리 경매장 아이템 매물 스크린샷이다.
    아이템 툴팁 뒤 배경에 반투명하게 비치는 경매장 리스트의 가격도 반드시 주의 깊게 읽어내라.
    (마우스 커서가 올라간 첫 번째 줄 또는 강조된 줄의 가격을 억 단위 float로 변환. 예: 41억 9999만 9988 -> 41.99)
    또한 월드 통합 거래소 매물인지 확인해서, 아이콘이나 표시 텍스트에 'w' 또는 'W'가 붙어 있으면 is_world_auction을 true로, 없으면 false로 설정해라.
    마크다운 코드블록 없이 순수 단일 JSON 객체로만 응답해라.

    필드:
    - item_name: 아이템명 (string)
    - slot: 부위 (string)
    - starforce: 현재 스타포스 (int, 노작이면 0)
    - bonus_grade: 추옵 급수 (int, 추옵 불가면 0)
    - potential_pct: 윗잠 유효 주스탯% 합계 (int, 크뎀 1줄은 24로 근사)
    - additional_pct: 에디 유효 주스탯% + 공/마% 근사 합계 (int, 없으면 0)
    - price_eok: 경매장 매물 가격 억 단위 (float, 안 보이면 0)
    - is_world_auction: w 표시 여부 (boolean)
    """
    for uploaded in uploaded_files:
        image = Image.open(uploaded)
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[prompt, image],
            config=types.GenerateContentConfig(temperature=0.1),
        )
        raw_text = re.sub(r"^```json\s*|\s*```$", "", response.text.strip())
        try:
            item_json = json.loads(raw_text)
            item_json["source_file"] = uploaded.name
            results.append(item_json)
        except Exception:
            results.append({
                "item_name": f"인식 실패 ({uploaded.name})",
                "slot": "기타",
                "starforce": 0,
                "bonus_grade": 0,
                "potential_pct": 0,
                "additional_pct": 0,
                "price_eok": 0.0,
                "is_world_auction": False,
                "source_file": uploaded.name,
            })
    return results

def calc_final_dmg_efficiency(item_row, tariff_eok: float, sell_recovery_eok: float, base_stat_power: float):
    item_power = (
        item_row["starforce"] * 12.0
        + item_row["bonus_grade"] * 1.0
        + item_row["potential_pct"] * 10.5
        + item_row["additional_pct"] * 10.0
    )
    est_fd_gain = round((item_power / max(base_stat_power, 500.0)) * 10.0, 3)
    applied_tariff = tariff_eok if item_row.get("is_world_auction", False) else 0.0
    real_cost = max(item_row["price_eok"] + applied_tariff - sell_recovery_eok, 0.1)
    eff_per_100b = round((est_fd_gain / real_cost) * 100.0, 3)
    return est_fd_gain, round(real_cost, 2), applied_tariff, eff_per_100b

st.title("메이플 스펙업 효율 결론 AI")
st.caption("캐릭터 전체 스펙 조회(장비/심볼/헥사/어빌/하이퍼) + 경매장 스샷 결론 카드")

with st.sidebar:
    st.header("목표 및 비용 설정")
    current_tier = st.selectbox("현재 환산 (만)", TIER_LIST, index=10)
    target_tier = st.selectbox("목표 환산 (만)", TIER_LIST, index=13)
    budget_eok = st.number_input("총예산 (억 메소)", min_value=10.0, value=900.0, step=10.0)
    tariff_eok = st.number_input("w 매물 관세 비용 (억)", min_value=0.0, value=20.0, step=5.0)
    sell_recovery = st.number_input("기존 템 평균 회수금 (억)", min_value=0.0, value=0.0, step=5.0)
    st.divider()
    st.subheader(f"목표 {target_tier}만 기준 세팅")
    st.info(get_benchmark(target_tier))

# 상단 캐릭터 조회 영역
col_search, col_btn = st.columns([3, 1])
with col_search:
    char_name = st.text_input("메이플스토리 닉네임", placeholder="닉네임 입력 후 불러오기 클릭", label_visibility="collapsed")
with col_btn:
    search_clicked = st.button("캐릭터 전체 스펙 불러오기", use_container_width=True, type="primary")

if search_clicked:
    if not NEXON_API_KEY:
        st.error("Streamlit Secrets에 NEXON_API_KEY가 등록되어 있지 않습니다.")
    elif not char_name.strip():
        st.warning("닉네임을 입력해 주세요.")
    else:
        with st.spinner("넥슨 API에서 장비/심볼/헥사/어빌/하이퍼스탯 조회 중..."):
            ocid = get_ocid(char_name.strip(), NEXON_API_KEY)
            if ocid:
                st.session_state["char_data"] = get_full_character_data(ocid, NEXON_API_KEY)
            else:
                st.error("캐릭터를 찾을 수 없습니다. 닉네임을 확인해 주세요.")

# 캐릭터 전체 스펙 표시 영역
if "char_data" in st.session_state:
    cd = st.session_state["char_data"]
    basic = cd.get("basic", {})
    stat_list = cd.get("stat", {}).get("final_stat", [])
    stat_dict = {s.get("stat_name"): s.get("stat_value") for s in stat_list}

    st.success(f"{basic.get('character_name', '')} | Lv.{basic.get('character_level', '')} {basic.get('character_class', '')} | 월드: {basic.get('world_name', '')}")

    t1, t2, t3, t4, t5 = st.tabs(["핵심 스탯", "착용 장비", "심볼", "6차 헥사", "어빌 / 하이퍼스탯"])

    with t1:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("전투력", f"{int(stat_dict.get('전투력', 0)):,}")
        m2.metric("보스 몬스터 데미지", f"{stat_dict.get('보스 몬스터 데미지', 0)}%")
        m3.metric("방어율 무시", f"{stat_dict.get('방어율 무시', 0)}%")
        m4.metric("크리티컬 데미지", f"{stat_dict.get('크리티컬 데미지', 0)}%")

        m5, m6, m7, m8 = st.columns(4)
        m5.metric("STR", stat_dict.get("STR", 0))
        m6.metric("DEX", stat_dict.get("DEX", 0))
        m7.metric("INT", stat_dict.get("INT", 0))
        m8.metric("LUK", stat_dict.get("LUK", 0))

    with t2:
        items = cd.get("equip", {}).get("item_equipment", [])
        if items:
            eq_rows = []
            for it in items:
                pot = " / ".join(filter(None, [it.get("potential_option_1"), it.get("potential_option_2"), it.get("potential_option_3")]))
                add_pot = " / ".join(filter(None, [it.get("additional_potential_option_1"), it.get("additional_potential_option_2"), it.get("additional_potential_option_3")]))
                eq_rows.append({
                    "부위": it.get("item_equipment_slot"),
                    "아이템명": it.get("item_name"),
                    "스타포스": f"{it.get('starforce', 0)}성",
                    "윗잠": pot,
                    "에디": add_pot,
                })
            st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)
        else:
            st.info("장비 정보가 없습니다.")

    with t3:
        symbols = cd.get("symbol", {}).get("symbol", [])
        if symbols:
            sym_rows = [
                {
                    "심볼명": s.get("symbol_name"),
                    "레벨": s.get("symbol_level"),
                    "포스": s.get("symbol_force"),
                    "성장치": f"{s.get('symbol_growth_count', 0)} / {s.get('symbol_require_growth_count', 0)}",
                }
                for s in symbols
            ]
            st.dataframe(pd.DataFrame(sym_rows), use_container_width=True, hide_index=True)
        else:
            st.info("심볼 정보가 없습니다.")

    with t4:
        hexa_cores = cd.get("hexa", {}).get("character_hexa_core_equipment", [])
        if hexa_cores:
            hx_rows = [
                {
                    "코어명": c.get("hexa_core_name"),
                    "종류": c.get("hexa_core_type"),
                    "레벨": c.get("hexa_core_level"),
                }
                for c in hexa_cores
            ]
            st.dataframe(pd.DataFrame(hx_rows), use_container_width=True, hide_index=True)
        else:
            st.info("6차 헥사 코어 정보가 없습니다.")

    with t5:
        c_ab, c_hy = st.columns(2)
        with c_ab:
            st.subheader("어빌리티")
            ab_list = cd.get("ability", {}).get("ability_info", [])
            for ab in ab_list:
                st.write(f"- [{ab.get('ability_grade')}] {ab.get('ability_value')}")
        with c_hy:
            st.subheader("하이퍼스탯 (현재 프리셋)")
            hy_preset = cd.get("hyper", {}).get("use_preset_no", "1")
            hy_list = cd.get("hyper", {}).get(f"hyper_stat_preset_{hy_preset}", [])
            hy_rows = [{"스탯": h.get("stat_type"), "레벨": h.get("stat_level"), "증가량": h.get("stat_increase")} for h in hy_list if h.get("stat_level", 0) > 0]
            if hy_rows:
                st.dataframe(pd.DataFrame(hy_rows), use_container_width=True, hide_index=True)

st.divider()

# 하단 경매장 스크린샷 분석 및 결론 카드
col1, col2 = st.columns([1, 1.3])

with col1:
    st.subheader("경매장 매물 스크린샷 업로드")
    uploaded_files = st.file_uploader(
        "스샷 업로드 (반투명 배경 가격 + w 여부 자동 인식)",
        type=["png", "jpg", "jpeg"],
        accept_multiple_files=True,
    )
    if uploaded_files and st.button("결론 카드 추출하기", use_container_width=True):
        if not GEMINI_API_KEY:
            st.error("Streamlit Secrets에 GEMINI_API_KEY 설정이 필요합니다.")
        else:
            with st.spinner("스샷 옵션·가격·w 여부 분석 중..."):
                st.session_state["parsed_items"] = parse_item_screenshots(uploaded_files[:15], GEMINI_API_KEY)

with col2:
    st.subheader("결론 카드 (100억 당 최종뎀 효율 순)")
    base_power = current_tier * 300.0

    if "parsed_items" in st.session_state and st.session_state["parsed_items"]:
        df = pd.DataFrame(st.session_state["parsed_items"])
        calcs = [
            calc_final_dmg_efficiency(row, tariff_eok, sell_recovery, base_power)
            for _, row in df.iterrows()
        ]
        df["최종뎀상승"] = [c[0] for c in calcs]
        df["실지출(억)"] = [c[1] for c in calcs]
        df["적용관세"] = [c[2] for c in calcs]
        df["100억당효율"] = [c[3] for c in calcs]
        df = df.sort_values(by="100억당효율", ascending=False).reset_index(drop=True)

        for idx, r in df.iterrows():
            w_tag = f"w 매물 (관세 +{int(r['적용관세'])}억)" if r["is_world_auction"] else "일반 매물 (관세 없음)"
            st.markdown(f"""
            <div class="maple-card">
                <div class="maple-card-title">{r['item_name']} ({r['starforce']}성 / 윗잠 {r['potential_pct']}%)</div>
                <div class="maple-card-mid">{r['slot']} | {w_tag}</div>
                <div class="maple-card-eff">100억 당 최종뎀 {r['100억당효율']}% 효율</div>
                <div class="maple-card-sub">경매장가 {r['price_eok']}억 | 실지출 {r['실지출(억)']}억 | 예상 최종뎀 +{r['최종뎀상승']}%</div>
            </div>
            """, unsafe_allow_html=True)

        with st.expander("원본 추출 데이터 표 보기"):
            st.dataframe(df[["item_name", "slot", "starforce", "potential_pct", "is_world_auction", "price_eok", "적용관세", "실지출(억)", "100억당효율"]], use_container_width=True, hide_index=True)
    else:
        st.info("왼쪽에서 경매장 매물 스크린샷을 올리고 [결론 카드 추출하기]를 눌러주세요.")
