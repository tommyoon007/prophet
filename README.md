# 🔮 예언자 (Prophet)

마치 예언자처럼 세계의 모든 뉴스를 취합해 **국제 표준 GICS 25개 산업군 + AI·인공지능 테마 + 거시·크립토·한국 = 29개 산업군**의 **과거·현재·미래 펀더멘탈**을 추적하고, **공포/과열 게이지와 5단계 날씨**로 표현하는 PWA입니다.

- **라이브**: https://prophet-383.pages.dev
- **저장소**: https://github.com/tommyoon007/prophet
- **구성**: 정적 PWA(`public/` — Cloudflare Pages) + Python 데이터 파이프라인(`scripts/update_data.py`) + GitHub Actions 하루 2회 자동 갱신(`.github/workflows/daily-update.yml`)

## 29개 산업군 (GICS 25개 Industry Group + AI·인공지능 테마 + 거시·글로벌 + 크립토·디지털자산 + 한국 증시)

| # | 산업군 | id | 대표 지표(차트) | 구성 종목 |
|---|------|----|------|-----------|
| 1 | 🛢️ 에너지 | `energy` | XLE | XLE, XOM, CVX, OXY |
| 2 | ⛏️ 소재 | `materials` | XLB | XLB, LIN, FCX, NEM |
| 3 | 🏗️ 자본재·방산 | `capital-goods` | XLI | XLI, ITA, CAT, GE, RTX |
| 4 | 🧾 사업서비스 | `comm-services` | XLI | XLI, ADP, PAYX, CTAS, RSG |
| 5 | 🚚 운송·물류 | `transportation` | IYT | IYT, UNP, DAL, UPS |
| 6 | 🚗 자동차·부품 | `autos` | CARZ | CARZ, TSLA, GM, F, APTV |
| 7 | 👟 내구재·의류 | `durables-apparel` | XLY | XLY, NKE, LULU, DHI |
| 8 | 🍽️ 소비자서비스 | `consumer-services` | PEJ | PEJ, MCD, SBUX, BKNG, WYNN |
| 9 | 🛍️ 유통·소매 | `disc-retail` | XRT | XRT, AMZN, HD, TJX |
| 10 | 🛒 필수소매 | `staples-retail` | XLP | XLP, WMT, COST, KR, TGT |
| 11 | 🥤 식음료·담배 | `food-bev` | PBJ | PBJ, KO, PEP, PM, MO |
| 12 | 🧴 가정·개인용품 | `household` | XLP | XLP, PG, CL, KMB, EL |
| 13 | 🩺 의료기기·서비스 | `health-equip` | IHI | IHI, ISRG, ABT, UNH |
| 14 | 🧬 제약·바이오 | `pharma-biotech` | XLV | XLV, LLY, JNJ, MRK |
| 15 | 🏦 은행 | `banks` | KBE | KBE, JPM, BAC, WFC |
| 16 | 💳 금융서비스 | `financial-services` | XLF | XLF, BRK-B, V, MA, GS |
| 17 | ☂️ 보험 | `insurance` | IAK | IAK, PRU, AIG, MET, PGR |
| 18 | 💻 소프트웨어 | `software` | IGV | IGV, MSFT, ORCL, CRM, PLTR |
| 19 | 📱 기술하드웨어 | `tech-hardware` | XLK | XLK, AAPL, ANET, CSCO, DELL |
| 20 | 🧠 반도체·장비 | `semiconductors` | SMH | SMH, SOXX, NVDA, AVGO, TSM |
| 21 | 📡 통신 | `telecom` | IYZ | IYZ, T, VZ, TMUS |
| 22 | 🎬 미디어·엔터 | `media` | XLC | XLC, META, GOOGL, DIS, NFLX |
| 23 | ⚡ 유틸리티·전력 | `utilities` | XLU | XLU, CEG, VST, NEE |
| 24 | 🏢 리츠(REITs) | `reits` | XLRE | XLRE, VNQ, AMT, PLD |
| 25 | 🏘️ 부동산관리·개발 | `realestate-mgmt` | IYR | IYR, CBRE, CSGP, JLL, HHH |
| 26 | 🤖 AI·인공지능 | `ai` | IGPT | IGPT, NVDA, MSFT, GOOGL, META, PLTR |
| 27 | 🌍 거시·글로벌 | `macro` | SPY | SPY, ^TNX, CL=F, ^VIX, DX-Y.NYB |
| 28 | 🪙 크립토·디지털자산 | `crypto` | BTC-USD | IBIT, BTC-USD, MSTR, COIN |
| 29 | 🇰🇷 한국 증시 | `korea` | ^KS11 | ^KS11, ^KQ11, 005930.KS, 000660.KS |

## 💰 무료 스마트머니 지표 (`scripts/smart_money.py`)

매 실행마다 완전 무료 공개 데이터로 수급·실적 지표를 새로 수집해 각 섹터의 `smart_money` 필드와 `data/forecast_history.json` 스냅샷에 저장합니다. 외부 API 실패는 모두 건너뛰고 본체 수집은 계속됩니다.

| 지표 | 출처 | 내용 |
|---|---|---|
| SEC Form 4 내부자 매수/매도 | SEC EDGAR (`data.sec.gov/submissions/CIK*.json` + 원문 XML, User-Agent 연락처·요청 간 0.12초 간격) | 최근 30일 미국 상장 개별주 임원의 **재량 시장 매수(P)·매도(S)** 건수·주식 수·거래금액, 순매수/순매도 판정. 제외: RSU 지급 A·원천징수 F·옵션 행사 M·증여 G 등 비재량 코드, **Rule 10b5-1 자동 계획**(`aff10b5One` 체크박스/각주 문구), **$25,000 미만 또는 가격 미상 소액**. 제외 건수는 `planned_10b5_excluded`·`small_tx_excluded`, 최상위 `smart_money.insider_filter` 에 남김 |
| ETF·대표종목 자금 흐름 근사치 | Yahoo Finance 일봉 고가·저가·종가·거래량 | 20일 Chaikin Money Flow 누적 달러 자금 흐름(`flow_20d_usd_b`), 유입/유출 비율(`flow_ratio_20d_pct`), 거래량 비율(`volume_ratio_20d`), 20일 가격 변화. 섹터에 ETF가 있으면 ETF 우선(암호화폐는 IBIT), 주요 ETF(XLK·XLF·XLE·XLV·XLI·ITA·SOXX·IBIT 등 22개)는 `smart_money.etf_flows`에도 별도 저장 |
| 실적 서프라이즈율 | yfinance `earnings_history` | 종목별 최근 분기 EPS 서프라이즈(%), 최근 4분기 평균·비트 수. 섹터 평균은 이상치(±100%)를 완화(윈저라이즈) |
| 애널리스트 목표가·등급 변화 | yfinance `upgrades_downgrades`, `analyst_price_targets` | 최근 30일 등급 상향/하향 건수, 목표가 상향/하향·평균 변화율(%), 컨센서스 목표가 여력. 30일 내 기록이 없으면 '가장 최신 기록 기준 30일 창'으로 폴백하고 `window_fallback=true`로 표시 |
| ETF 옵션 수급 — PCR·평균 IV | MarketData.app (`/v1/options/expirations/{SYM}/` → `/v1/options/chain/{SYM}/?expiration=YYYY-MM-DD`, `scripts/options_flow.py`) | 29개 산업군 대표 ETF(중복 섹터는 같은 ETF 공유, 유니크 26개)의 **0DTE 제외 20~45일 대표 월물 1개** 옵션 체인. 풋/콜 미결제약정 비율(`pcr_oi`)·거래량 비율(`pcr_volume`), 평균 IV(`avg_iv_pct` — 현물 ±5% 행사가·유효 IV 3~300%·양방향 호가 레그의 OI 가중 평균), 콜/풋 OI·거래량 합계. 신호 `tone`: PCR ≥ 1.2 `bear`(풋 우위·하락 헤지) / ≤ 0.8 `bull`(콜 우위) / 그 외 `neutral`, **총 OI 2,000계약 미만은 `thin`(표본 적음, 2026-12-23 500→2,000 상향)**. 하루 최대 52크레딧(26 ETF × 만기목록 1 + 체인 1)으로 제한하고 `scripts/.cache/marketdata_options_YYYY-MM-DD.json` 하루 캐시 사용(같은 날 재실행 시 API 0회, 키가 없어도 오늘 캐시가 온전하면 캐시로 재계산). `MARKETDATA_API_KEY` 는 환경변수에서만 읽고, 없으면 에러 없이 이전 `sectors.json`의 `smart_money.options` 로 폴백 |

각 섹터 상세 상단(기상 카드)에는 `🏛️ 내부자`, `💵 ETF 자금`, `📊 실적`, `🎯 애널`, `📈 옵션` 5개 칩이 작은 지표 줄(`.smrow`, flex-wrap)로 표시됩니다. 옵션 수급은 `smart_money.options`(구조화)와 `smart_money.summary`·`weather.summary` 문장 끝에 한 줄로 반영되고 `weather.options_tone`·`weather.options_note` 에도 남습니다. `scripts/update_data.py` 는 `collect_smart_money()` 를 호출해 `smart_money.tickers` 에 종목별 축약본도 저장하므로 `quant-investing` 이 종목 교차 컨텍스트(`crossContext`)에 그대로 씁니다.

### 📈 ETF 옵션 수급 상세 (`scripts/options_flow.py`, 2026-12-21 추가)

- **호출 예산(Free Forever 하루 100크레딧 대응)**: 티커당 `만기목록 1크레딧 + 대표 만기 체인 1크레딧 = 2크레딧`. 유니크 ETF 26개 × 2 = **최대 52크레딧/일**(`daily_call_budget()`), 일일 호출 예산 도달 시 남은 티커는 건너뛰고 이전 값으로 폴백합니다. 날짜(KST)별 캐시 `scripts/.cache/marketdata_options_YYYY-MM-DD.json`(gitignore, 최근 7일 유지)에 원본 체인을 저장해 같은 날 재실행은 API 0회.
- **만기 선택 (`pick_expiration`)**: 만기목록에서 잔존일 7일 미만(0DTE·초단기)을 제외하고, 오늘(ET) 기준 20~45일 창의 **세 번째 금요일(표준 월물)** 중 가장 가까운 1개 → 없으면 20~45일 창의 가장 가까운 만기 → 없으면 7일 이상 가장 가까운 만기. 오늘 수집분은 전 종목 `2027-01-15` 만기(29 DTE)로 통일됐습니다.
- **산업군 → 대표 옵션 ETF 매핑(`SECTOR_OPTION_TICKERS`)**: energy XLE · materials XLB · capital-goods XLI(+ITA) · comm-services XLI · transportation IYT · autos/durables-apparel/consumer-services XLY · disc-retail XRT · staples-retail/food-bev/household XLP · health-equip IHI · pharma-biotech XLV · banks KBE · financial-services XLF · insurance IAK · software IGV · ai IGV · tech-hardware XLK · semiconductors SMH(+SOXX) · telecom IYZ · media XLC · utilities XLU · reits/realestate-mgmt XLRE · macro SPY(+QQQ·IWM) · crypto IBIT · korea EWY.
- **평균 IV 필터**: 현물가 ±5% 행사가의 유효 IV(0.03 < IV < 3.0 — MarketData 의 `0.0001` 자리표시자 제외), 양방향 호가(`bid>0`·`ask>0`·`ask ≤ 5×bid`)가 2개 이상이면 그 레그만 OI 가중 평균, 아니면 호가 조건만 풀고 계산, 그래도 없으면 `null`. `iv_samples`·`iv_basis` 에 근거를 남깁니다.
- **폴백**: `MARKETDATA_API_KEY` 없음 → API 호출 0 · 이전 수집값 유지. 만기목록/체인 402·빈 응답 → 402 메시지의 `latest available is YYYY-MM-DD` 또는 직전 평일 `date=` 로 재시도. 모든 요청 실패 시 이전 값 유지(본체 수집 계속).
- **저장 위치**: `sectors[].smart_money.options`(symbol·expiration·dte·data_date·spot·call_oi·put_oi·pcr_oi·pcr_volume·avg_iv_pct·iv_samples·thin·tone·pcr_label·summary·related), 최상위 `smart_money.options`(캐시·호출 수·쿼터 헤더·오류), `forecast_history.json` 의 섹터별 `smart_money.options` 스냅샷, `weather.options_tone`·`weather.options_note`, `meta.sources` 한 줄.

## 화면 구성

- **📈 상단 주간 변동 그래프 (2026-12-23 추가)**: 맨 위 `🔮 예언자` 타이틀·상태줄 바로 아래, 섹터 버튼 그리드 바로 위의 콤팩트 카드. `data/forecast_history.json` 에 실제 누적된 `data_asof` 스냅샷만 사용해 전체 29개 평균의 **상승 예측 비중**(3개월 보정 기대수익률이 +인 섹터 비중 %)을 선 그래프로 그리고, 직전 스냅샷 대비 변동(▲/▼ %p)·평균 온도·3개월 기대 평균을 함께 표시합니다. 섹터를 선택하면 해당 섹터의 **기상 온도(0~100)** 추이로 연동됩니다. 기록이 20포인트를 넘으면 ISO 주차별 마지막 스냅샷으로 자동 주간 집계되며, 프론트엔드 수정 없이 매일 자동으로 자랍니다(가짜 과거 데이터 없음).
- **🗺️ 전체 요약 (전 섹터 기상판)**: 29개 산업군의 날씨 카드 그리드(온도·5단계 게이지·한 줄 요약·대표 1일 등락). 기본 화면이며, 마지막으로 본 섹터는 `localStorage("prophet:sector")`에 저장되어 새로고침 후에도 유지됩니다.
- **섹터 상세 4단 구성**
  1. **오늘의 기상예보**: 0~100 온도 + 5단계 게이지(⛈️ 0~20 태풍/극단 공포 → 🌧️ 21~40 흐림/불안 → ⛅ 41~60 구름조금/중립 → ☀️ 61~80 맑음/강세 → 🔥 81~100 폭염/과열 주의) + 펀더멘탈/수급·모멘텀/뉴스 심리 3개 서브 점수.
  2. **펀더멘털 추적**: 1년 가격 + 150일·300일 이동평균선 SVG 차트(**터치·클릭 고정 마커 + 차트 아래 고정 판독 바**: 누른 지점에 세로 십자선·점 마커가 잠금되고, 같은 자리를 다시 누르거나 `해제 ✕`로 풀림. 데스크톱 호버는 미리보기. 롱프레스 텍스트 선택·Google 검색 팝업 차단, 1년/6개월/3개월) + **향후 약 3개월(60거래일) 3갈래(강세·기본·약세) 굴곡 예상 구간**(소프트 그린/레드 음영 밴드, 기본 점선, 오른쪽 끝 `강세 +X%`·`기본 +Y%`·`약세 −Z%` 태그, 축 라벨 `현재`/`예상`, 미래 구간 150/300일선 점선 연장), 과거(1년·6개월·1개월 수익률, 52주 고저, 고점 대비)·현재(현재가, RSI14, 150/300선 이격, 트레일링 PER)·미래(선행 PER, EPS·매출 성장 전망, 목표가 여력) + 구성 종목 카드. 각 카드 제목 옆에는 **5단계 신호등 배지**(매우 좋음·좋음·보통·주의·나쁨, 2026-12-24 추가)가 붙고, 그 아래 한 줄 판정 근거(1년·6개월·낙폭 / 150·300일선·RSI / 3개월 기대·목표가 여력)를 표시합니다. 미래 예상은 `future.calibrated.expected_3m_pct`를 사용하며(없으면 목표가 여력 3/12 환산 → 기상 점수·최근 3개월 추세 폴백), 아래 굴곡·시나리오 식으로 강세/기본/약세 세 경로를 그립니다.
  2-1. **기상 카드 아래 스마트머니 칩 + 뉴스/주가 괴리 박스**: 스마트머니 칩 5종(`🏛️ 내부자` · `💵 ETF 자금` · `📊 실적` · `🎯 애널` · `📈 옵션` PCR/평균 IV)이 표시되고, 괴리 신호가 있으면 `🟢 바닥 매집 의심` 또는 `🔴 고점 물량 소화 주의` 박스가 붙습니다(뉴스 심리·5일·1개월·강도).
  3. **세계 뉴스 취합 & 미묘한 호재·악재 해석**: 표면 라벨(호재/악재/중립) → **미묘한 속뜻**(실질 호재, 미묘한 호재, 표면 악재→선반영/중립, 표면 호재→단기 과열 주의, 미묘한 악재, 실질 악재)과 한국어 해설, 출처·KST 시각·원문 링크. 접었다 펼 수 있는 RSS 원문 헤드라인(`raw_news`)도 함께 표시.
  4. **미래 1~3개월 기상 전망**: 요약 + 상승 촉매 / 리스크 / 지켜볼 레벨.

## 🛡️ 크래시 레이더 연동 & 미래 곡선 낙관 편향 보정

`scripts/update_data.py`는 매 실행마다 **market-crash-alert**(`https://tommyoon007.github.io/market-crash-alert/data.json`)의 최신 위험지수(0~100)를 불러와 `data/sectors.json`의 `crash_radar`에 요약을 저장합니다. `scripts/crash_radar.py`는 market-crash-alert `app.js`의 위험지수 계산식(지표 21개·그룹 4개·수준 55%+백분위 45%·모멘텀 보정)을 순수 Python으로 옮긴 포트로, quickjs 없이 GitHub Actions에서도 동일한 점수를 계산합니다. 호출 실패 시 로컬 사본 → 이전 `crash_radar` 순으로 폴백합니다.

```jsonc
"crash_radar": {
  "score": 30, "status": "safe", "status_text": "낮음", "band_label": "관심",
  "groups": {"credit": 57, "market": 14, "financial": 12, "recession": 21},
  "vix": 17.39, "vvix": 87.58, "hy_oas": 3.71, "hyg": 76.26, "hyg_chg20": -0.51,
  "yield_spread_10y2y": 0.17, "yield_spread_10y3m": 0.56, "sp500_200ma_gap": -1.06,
  "latest_observation": "2026-12-18", "updated_at": "2026-12-19T01:31:37+00:00", "live": true, "stale": false
}
```

### 3개월(60거래일) 미래 곡선 보정식 (`future.calibrated`)

기존에는 월가 애널리스트 12개월 목표가 여력을 그대로 3개월로 환산(`목표가 여력 × 3/12`)해 거의 모든 섹터가 가파르게 상승했습니다. 이를 아래처럼 보정합니다(모든 계수는 `scripts/crash_radar.py`의 `CALIB`·`SECTOR_RISK_BETA`에 공개).

1. **낙관 편향 보정**: 원계 목표가 여력 `tu` → `14% × tanh(tu / 42) × 신뢰도`, 신뢰도 = `0.45 + 0.55 × clamp(기상점수/60, 0, 1)` (상한 ±14%/년, 기상이 나쁜 섹터는 목표가 신뢰도를 깎음)
2. **기상 톤**: `(기상점수 − 50) / 50 × 7%`
3. **6개월 추세**: `clamp(6개월 수익률, ±30%) × 0.18`
4. **150일선 역풍**: 150일선 아래 −10%~−40% 구간에서 최대 `−4%`
5. **크래시 리스크 드래그**: `macro_stress = 0.65×총점 + 0.20×신용 + 0.15×시장`, `stress = clamp((macro_stress − 25)/65, 0, 1)` → `−(stress^1.15) × 20% × β` (섹터 민감도 β: 크립토 1.6 · 한국·반도체 1.35 · 방어주 0.45~0.65)
6. **12개월 기대** = `0.45×목표가보정 + 0.25×기상톤 + 0.18×추세 + 0.12×기준선(5%) + 150일선역풍 + 크래시드래그` (목표가 없는 거시·리츠는 기상톤 0.35·추세 0.30·기준선 0.35)
7. **3개월 기대** = `(1 + 12개월 기대)^(60/252) − 1` → `future.calibrated.expected_3m_pct`로 저장하고 차트 투영선·판독 바·미래 카드에 표시

> **방향 라벨 경계 확인(2027-01-01, 변경 없음)**: `direction` 은 보정 3개월 기대 `expected_3m_pct ≥ +0.5% → 상향`, `≤ −0.5% → 하향`, 그 사이 `→ 보합` 입니다(`scripts/crash_radar.py` `calibrate_future`). 승률표(win-rate)는 이 라벨을 **3거래일 실현 수익률 ±1.0%** 로 채점하므로 시간축(3개월 기대 vs 3거래일 실현)과 경계(±0.5% vs ±1.0%)가 다릅니다 — 승률표 화면·규칙에 이 차이와 같은 3거래일 수익률에 ±0.5%를 적용한 보조 적중률(`altBoundary`)을 표시합니다. 이 라벨 정의·임계값은 바꾸지 않습니다.

같은 스트레스로 **기상 온도**도 `−(stress^1.15) × 10점 × β`만큼 가볍게 감점합니다(`weather.base_score`·`weather.crash_adjust`에 근거 보존, `weather.score`가 보정 후 값). 크래시 위험지수가 30(관심)일 때는 −0.4~−1.4점, 48(주의)이면 −1.7~−6.1점, 62 이상이면 방어주까지 −3점 이상 감점되며 3개월 곡선이 보합·하향으로 돌아섭니다.

화면에는 전체 요약 히어로와 🌍 거시·글로벌 상세 상단에 **🛡️ 크래시 레이더 연동** 스트립(점수·등급·VIX·VVIX·HY OAS·HYG·10Y−2Y·그룹 점수)이 표시되고, 모든 섹터 상세의 기상 카드에 보정 요약 한 줄이 붙습니다.

### 3갈래(강세·기본·약세) 굴곡 미래 그래프 (`public/index.html` `drawChart`)

오른쪽 미래 구간(60거래일)은 단순 직선이 아니라 **강세(`#2f9e62`) / 기본(`#7aa1d3` 점선) / 약세(`#d9534f`)** 세 경로와 두 음영 밴드(강세–기본 소프트 그린, 기본–약세 소프트 레드)로 그립니다. 모든 경로는 최신 실제 종가 `C0`에서 시작하고, 끝값은 보정 데이터에 정확히 고정됩니다.

- **기본 경로 끝값** = `C0 × (1 + expected_3m_pct/100)` (보정 3개월 기대에 정확히 수렴)
- **강세/약세 끝값** = `기본 끝값 × exp(±0.85σ)`, `σ = sdD × √60` (최근 1년 일간 로그수익률 표준편차)
- **기본 경로 곡률**(u = 1..60/60, 모든 보정은 u=0·u=1에서 0):
  - 최근 모멘텀(1개월 수익률 60% + RSI 위치 40%, `mom∈[-1,1]`) → 초기 임펄스·중기 소화·후기 수렴 파동 `0.19σ·tanh(1.8·mom+0.35)·sin(2πu)·e^(−1.3u)`
  - **150·300일선 상호작용**: 현재가가 MA 아래 8% 이내(저항)면 접근 시점에 멈춤·눌림(가우시안, `−0.18σ×강도`), 위 8% 이내(지지)면 가벼운 되돌림 테스트 후 반등. 미래 구간에는 최근 20거래일 기울기(일 ±0.06% 외삽 제한)로 연장한 MA 점선을 함께 표시
  - **크래시 레이더 스트레스** `stress = clamp((score−20)/55, 0, 1)` → 중기 소화·눌림 `−(0.04+0.13·stress)σ` 가우시안(u≈0.55)
- **강세 경로** = `기본 + 0.85σ·√u·(1−e^(−j/5)) + 0.06σ·(0.55+0.45·mom)·sin(πu)` (돌파 가속 곡선), **약세 경로** = `기본 − 0.85σ·√u·(1−e^(−j/5)) − (0.04+0.10·stress)σ·sin(πu)` (스트레스 추가 눌림)
- **오른쪽 끝 태그**: `강세 +X%` / `기본 +Y%` / `약세 −Z%`(현재가 대비), 끝점 겹침 시 최소 12.5px 간격으로 밀고 리더선으로 연결. 미래 구간 판독 바에는 해당 일의 3갈래 예상가(%)·MA 저항/지지·크래시 레이더·모멘텀·보정 근거를 표시합니다.
- **터치 마커·하단 고정 판독 바 (v6)**: 그래프를 탭/클릭(또는 드래그)하면 그 x위치에 세로 십자선과 점 마커가 **잠금**됩니다 — 과거 날짜는 파란 점(종가) 1개, 미래 예상일은 강세(초록)·기본(뮤트 블루)·약세(레드) 3색 점. 차트 바로 아래 고정 판독 바(`#cbar`, 차트를 가리지 않음)에 날짜/거래일 전·후, 종가·전일 대비·150/300일선 이격(과거) 또는 강세/기본/약세 예상가(%)·MA 컨텍스트·크래시 레이더 한 줄·보정 근거(미래)를 표시합니다. 다른 지점을 탭하면 마커가 이동하고, 같은 지점을 다시 탭하거나 `해제 ✕` 버튼을 누르면 해제되며, 섹터·기간(1년/6개월/3개월)을 바꾸면 자동 해제됩니다. 아무것도 잠그지 않았을 때(초기 로드·섹터/기간 전환·`해제 ✕`·같은 지점 재탭·호버 이탈 후)는 하단 바가 최신 실제 데이터 포인트(`📍 현재 (기본)`)를 기본값으로 표시합니다 — 날짜·종가·전일 대비·150/300일선 값과 이격, 해제 버튼 없음, 작은 안내 `· 그래프 터치 시 해당 위치 고정`, 십자선 없이 기존 `현재` 도트만 유지. 데스크톱에서는 호버로 미리보기를 띄우며 클릭으로 잠급니다(잠금 중에는 호버가 잠금을 덮지 않음). `.chartbox`·SVG·SVG `<text>`에 `user-select:none; -webkit-touch-callout:none; touch-action:pan-y;`와 텍스트 `pointer-events:none`, `contextmenu`·`selectstart`·`pointerdown` 차단을 적용해 모바일 Chrome 롱프레스 텍스트 선택·"Google 검색" 팝업을 막습니다. 위젯 상태는 `state.lock = {sector, range, idx}`로만 유지하며 창 크기 변경(리사이즈) 시 같은 잠금을 복원해 다시 그립니다.
- 과거 실선(종가 `#4e9bff`, 150일선 `#ffc857`, 300일선 `#a78bfa`)과 구분되도록 미래 3경로는 반 채도·낮은 불투명도로 그립니다.

## 🔗 교차 지표 연동 (mnav · stock-radar)

`scripts/cross_sources.py`가 매 실행마다 다른 공개 앱의 JSON을 안전하게 읽어옵니다(실패 시 로컬 사본 → None, 본체 수집은 계속).

| 출처 | 읽는 것 | 어디에 기록되나 |
|---|---|---|
| `mnav/data.json`·`mnav/ma.json`·`mnav/history.json` | BTC MVRV Z-Score·실현가격, 주봉선(150·300·480·500·524주 등) 현재가 위치, MSTR mNAV·BTC 보유량 | `sectors.json` → `crypto.cross`(+`cross_summary`), 최상위 `cross_indicators.mnav` |
| `stock-radar/data/radar.json` | 보유 29종목의 150일·300일·150주·300주선 위/아래·지지 테스트(선 위 0~+3%) 비율, 평균 RSI | `sectors.json` → `macro.cross`(+`cross_summary`), 최상위 `cross_indicators.stock_radar` |

`data/forecast_history.json`(일일 기준점 스냅샷, `data_asof` 별 1건)은 `update_data.py`가 직접 기록·병합하며, 각 항목의 `cross`에 `mnav`·`stock_radar` 요약과 `crash_score`가, 섹터별 `expected_3m_pct`·`expected_12m_pct`·`direction`이 함께 남습니다(기존 `recorded_at`·`base/bull/bear` 키는 보존). `public/data/forecast_history.json` 사본도 같이 갱신됩니다. 각 섹터 스냅샷에는 `price`와 함께 그 가격을 기록한 대표 심볼 `symbol`(섹터 `primary`)이 `price` 와 같은 `setdefault` 규칙으로 고정 저장되어, 대표 ETF 가 교체된 뒤에도 승률표가 서로 다른 심볼의 가격을 비교(가짜 수익률)하지 않고 새 ETF 시계열로 리베이스/제외할 수 있습니다(2026-12-25 추가, 기존 스냅샷에도 `symbol` 백필). 기존 `ai_overlay.json` 우선 적용과 3갈래 그래프 로직은 바뀌지 않았습니다.
- **장중 부분봉 덮어쓰기 보호(F4, 2027-01-01)**: 같은 `data_asof`를 다시 쓰는 실행이 미국 정규장 마감(16:00 ET, 조기 폐장일 13:00 ET + 5분) 전이면 장중 부분봉으로 보고, 이미 저장된 스냅샷의 `price`·`weather_score`·`expected_3m_pct`·`expected_12m_pct`·`direction` 값을 덮어쓰지 않는다(새 `data_asof` 를 처음 기록할 때만 기록). 마감 뒤 실행은 확정 일봉 추이로 판정해 장중에 먼저 적힌 부분봉 기록을 확정값으로 승격한다(`session_complete: false→true`, `price` 도 같은 대표 심볼이면 확정 종가로 교체; 확정 뒤에는 `price`·`symbol` 짝 고정). 강제로 덮어쓰려면 `--force-history` 또는 환경변수 `PROPHET_FORCE_HISTORY=1`.

## 🛰️📊 파생 레이더 · 퀀트투자 비중복 교차 (shadow, 2026-12-23)

사용자 당부("정확도 올리는 게 중요하니 안 겹치게 조절 잘 해라 / 확률에 노이즈 안 끼게")에 따라, 다른 앱의 신호는 **예언자 점수·기대수익률에 더하지 않고(shadow)** 겹치지 않는 직교 신호만 기록·표시합니다. (`scripts/deriv_quant_cross.py`)

| 출처 | 가져오는 것 | 제외(중복) |
|---|---|---|
| `derivatives-radar` (Worker API `/api/us`·`/api/kr` + 공개 스냅샷 `derivatives-radar.pages.dev/data/predictions.json` 폴백) | **옵션 벽 거리**(콜 벽·풋 벽과 현재가 거리 %), **추정 GEX**(netM·ratio·regime·flip·flipDistPct), **공매도 5단계 신호등**(유동주식 대비 %·숏커버 일수 → 1~5단계) | PCR·IV·Max Pain·예측확률 — 스마트머니의 MarketData.app PCR·IV와 같은 계열이라 가져오지 않음 |
| `quant-investing` (`quant_data.json` 공개 JSON) | GICS 대분류 평균(기본 가중 40/35/25)·상위 3종목, 섹터 구성종목 점수, 「한박자 선행」 TOP 5/10 과 신규 진입·이탈·1위 변경 | 이평선·RSI·MACD·모멘텀 등 기술 지표 — 예언자와 겹쳐 점수에 일절 가산하지 않음 |

- **호출 예산**: Worker 는 섹터 대표 ETF(22) + 보유 29종목 + 섹터 대표 3종목(TSLA·MCD·COIN) + 한국 3종목(005930·000660·KOSDAQ) = 최대 56심볼을 `data/derivatives_cache.json` 의 **같은 KST 날짜 캐시**로 하루 1회만 호출합니다(07:30·13:00·18:30 실행이 같은 날 캐시를 공유). Worker 500(1101/1102 CPU·일시 오류)은 0.5~1.4초 쉬며 최대 3번 재시도하고, 실패는 캐시하지 않아 다음 실행에서 다시 시도합니다. 그래도 실패한 종목은 공개 스냅샷으로 폴백(`as_of` 그대로 표시)하고, 대표 ETF 가 끝내 실패한 섹터는 구성 종목 중 미국 개별주로 대체 시도합니다(예: 은행 KBE→JPM, 보험 IAK→PGR). `derivatives-radar` 저장소는 비공개여서 GitHub Actions 가 원본을 직접 읽지 못하고, 공개 사본(`derivatives-radar.pages.dev`)은 배포가 늦을 수 있어 1순위가 아닌 폴백으로 씁니다.
- **저장 위치**: 섹터별 `derivatives`(symbols[], primary_symbol, as_of, gex_regime, call_wall_dist_pct, put_wall_dist_pct, short, summary, shadow{applied:false, tilt_pp, parts, rule}) · `quant`(gics[], matched[], leaders, summary, shadow:true) · 최상위 `cross_indicators.derivatives`(보유종목 29 요약·섹터 요약·worker_calls·errors) · `cross_indicators.quant_investing`(leaders·top5·top10·top5_new·top5_out·leader_changed) · `shadow_signals` · `forecast_history.json` 스냅샷 `cross.derivatives/quant_investing` + 섹터별 `sectors[id].derivatives/quant`.
- **점수 미반영**: `weather.score`·`weather.breakdown`·`future.calibrated`(3·12개월 기대) 계산식은 바뀌지 않았습니다. `shadow.tilt_pp` 는 향후 승률 검증을 위한 **가상 보정 기록**(GEX 양수 +0.5p·음수 −0.5p, 콜 벽 아래 1% 이내 −0.5p, 풋 벽 위 1% 이내 +0.5p, ±1.0p 상한, **기준일이 미국 거래일 3거래일 초과 시 stale → 미계산**)이며 실제 점수에는 적용하지 않습니다.
- **화면**: 섹터 상세 기상 카드 아래 `🛰️ 파생 레이더 교차` 박스(심볼별 콜/풋 벽 거리·GEX·공매도 5단계 막대, 공매도 상세 줄, 가상 shadow 보정 줄)와 `📊 퀀트투자 참고` 박스(대분류 평균·상위·구성종목·전체 1위·TOP5 변동)가 붙고, 전체 요약 히어로에는 `🛰️ GEX 음수`·`🩳 공매도 4단계+`·`📊 퀀트 선행 TOP5(shadow)` 알약이 표시됩니다.
- **워크플로**: 워크플로 파일은 수정·푸시하지 않습니다(GitHub App 에 workflows 권한 없음). 대신 `stage_history_for_action()` 이 GitHub Actions(`GITHUB_ACTIONS=true`)에서 `data/derivatives_cache.json` 도 `git add` 해 두어, 기존 `git add … → commit → push` 단계가 `forecast_history.json` 과 함께 커밋하게 합니다(기존 시크릿·배포 흐름 그대로).

## 🧩 Pickle 미니앱 4종 교차 브리지 (`scripts/export_miniapp_bridge.py`, 2026-12-20)

Pickle 미니앱(🔌 반도체 가격 추적 · 📡 이평선 레이더 · 🗂️ 종목 뉴스_앨범 · 📈 매일 증시_브리핑)의 데이터·상태는 워크스페이스 안에만 있어 GitHub Actions 가 직접 읽지 못한다. 그래서 이미 매일 깨어나는 예약 작업(📈 미국장 마감 브리핑 12:00 · 🔮 예언자 13:00 · 🔌 반도체 가격 피벗 감시 20:00)이 실행될 때 **`scripts/export_miniapp_bridge.py`** 가 미니앱의 공개 시장 신호만 뽑아 `data/miniapp_signals.json` · `public/data/miniapp_signals.json` 으로 내보낸다(피클 한도 추가 0 — 결정론적 파이썬 스크립트, 보유 수량·계좌 등 개인정보 없음).

| 미니앱 | 추출 신호 | 예언자 반영 |
|---|---|---|
| 🔌 반도체 가격 추적 | DRAM5·DRAM4·NAND 현물가 추세·연속일·피벗, 고정거래가 모멘텀 → 종합 `상승`/`피벗/횡보`/`하락` | `semiconductors` 섹터 온도 보정(`weather.miniapp_adjust` 상승 +3p · 하락 −3p · 횡보 0) + `cross` 블록 |
| 📡 이평선 레이더 | 보유 29종목 + 지수·추가 7종목(SPY·QQQ·DIA·IWM·TSLA·COIN·AMD)의 150일·300일·150주·300주선 위치(`상승 근접`/`하락 근접`/`이탈`/`지지 유지`) | `macro.cross.miniapp` · `cross_indicators.miniapp` |
| 🗂️ 종목 뉴스_앨범 | 종목별 일별 뉴스 건수·호악재 급증(최근 45일 히스토리, 제목 유사 중복 기사 제거 후 — 원건수 `raw_n` 병기) | `macro.cross.miniapp` |
| 📈 매일 증시_브리핑 | 최신 마감 브리핑 심리 톤(`긍정`/`부정`/`혼조`) vs 실제 지수·종목 흐름, 매크로 ETF 자금 방향 | `macro.cross.miniapp` |

- `cross_sources.py::load_miniapp_signals()` 가 로컬 `data/` → `public/data/` → `https://prophet-383.pages.dev/data/miniapp_signals.json` 순으로 읽고, `update_data.py` 가 `cross_indicators.miniapp` · `forecast_history.json` `cross.miniapp` 에 요약을 남긴다.
- 다른 앱 사용처: 파생 레이더 화면의 📡 이평선·📰 뉴스 배지, 승률표의 교차 신호 4종(`반도체 현물가 상승` · `옵션벽 + 매물대 + 150/300일선 3중 합류` · `개별종목 뉴스 급증` · `증시 브리핑 심리 긍정`).
- 뉴스 중복 제거: 같은 `(date_kst[:10], ticker)` 안에서 제목을 소문자·매체 꼬리표(`- Yahoo Finance`·`| Bloomberg` 등)·문장부호·불용어 제거 후 토큰화해 정규화 제목이 같거나 토큰 **Jaccard ≥ 0.55**면 같은 사건 기사로 보고 먼저 올라온 1건만 남긴다(다른 매체 재게재·제목만 바뀐 재송고가 뉴스 급증 건수를 부풀리지 않게). `n`·`bull`·`bear`·`neutral`·`base`·`surge`는 모두 제거 후 건수 기준이며, 제거 전 원건수는 `raw_n`으로 남긴다.
- 수동 실행: `python3 scripts/export_miniapp_bridge.py [--source semi|radar|news|briefing] [--dry] [--no-extras]`
- `miniapp_signals.json` 의 `history`(반도체 28일 · 뉴스 45일 · 브리핑 20일 · 이평선 스냅샷 누적)는 승률표가 기록일(`asOf`) 기준으로 신호를 조회해 채점하는 데 쓰인다.

## 📰↔📈 뉴스 vs 주가 괴리 신호 (2026-12-20)

`scripts/update_data.py`가 매 실행마다 섹터별로 **AI 해석 뉴스의 심리 점수**(0~100 — `news[].impact` 가중 평균, 실질 호재 +2 ~ 실질 악재 −2)와 **대표 ETF·종목의 최근 5거래일·1개월 수익률**을 비교해 괴리 신호를 기록합니다.

| 신호 | 조건 | 의미 |
|---|---|---|
| 🟢 **바닥 매집 의심** (`accumulation`) | 뉴스 심리 **≤ 42**(악재 우위) + 5일 수익률 **≥ −0.5%** · 1개월 **≥ −2%**(버팀) | 악재가 쏟아지는데 주가가 안 빠짐 → 세력 매집 가능성 |
| 🔴 **고점 물량 소화 주의** (`distribution`) | 뉴스 심리 **≥ 58**(호재 우위) + 5일 **≤ +0.5%** · 1개월 **≤ +2%**(둔화) | 호재에도 주가가 못 오름 → 물량 소화·분산 가능성 |

- **저장 위치**: `sectors.json` 섹터별 `divergence {flag, label, strength, newsScore, price5dPct, price20dPct, note}` + 최상위 `divergence_summary {rule, accumulation[], distribution[], counts}` · `forecast_history.json` 섹터 스냅샷 `sectors[id].divergence` + 일자별 `divergence {accumulation[], distribution[], counts}`.
- **해석 뉴스가 없는 섹터**(AI 오버레이 `news` 미작성)는 `newsScore=null`로 괴리 판정을 하지 않습니다(임의 추정 금지).
- **화면**: 전체 요약 히어로에 괴리 알약(🟢 바닥 매집 의심 · 🔴 고점 물량 소화 · 강도), 섹터 카드 제목에 작은 배지(`매집?`/`물량?`), 섹터 상세 기상 카드 아래 `divbox`(근거: 뉴스 심리·5일·1개월·강도).
- `scripts/update_data.py`는 GitHub Actions(`GITHUB_ACTIONS=true`)에서 `data/forecast_history.json`·`public/data/forecast_history.json`을 `git add` 해 둔다 — 워크플로의 기존 `git add data/sectors.json data/charts.json public/data/sectors.json public/data/charts.json` → commit → push 단계가 이 파일들도 함께 커밋해 일별 스냅샷이 누적되게 한다(워크플로 파일 변경 없음).

## 데이터 파이프라인

```
Yahoo Finance (yfinance)  ──►  scripts/update_data.py  ──►  data/sectors.json + data/charts.json
Google News RSS (2~4 쿼리/섹터) ─┘                              └─► public/data/ 로 복사 → Pages 업로드
data/ai_overlay.json (Pickle AI 해석) ─┘ (우선 적용)
```

### 파일

- `data/sectors.json` — 화면이 읽는 **단일 진실 원천**. 섹터별 시세·지표·날씨·뉴스 해석·원문 헤드라인·전망.
- `data/charts.json` — 섹터별 대표 지표 1년 차트 시계열(`dates, close, ma150, ma300`). 2년치 일봉에서 150/300일선을 계산해 최근 252거래일만 저장.
- `data/ai_overlay.json` — **Pickle AI(일일 업그레이드)가 편집하는 파일**. 섹터별 `weather_ai`, `notes`, `news`, `outlook`. `update_data.py`가 실행될 때 `sectors.json`의 해당 필드보다 우선 적용된다.
- `scripts/crash_radar.py` — market-crash-alert 위험지수 순수 Python 포트 + 낙관 편향/크래시 리스크 보정 모델(`CALIB`, `SECTOR_RISK_BETA`).
- `scripts/cross_sources.py` — mnav·stock-radar 공개 JSON 교차 지표 수집·요약(crypto·macro 섹터 `cross`).
- `scripts/deriv_quant_cross.py` — 파생 레이더(옵션 벽·추정 GEX·공매도 5단계)·퀀트투자(섹터 순위·선행 TOP) 비중복 교차 신호(shadow, 점수 미반영) + `data/derivatives_cache.json` 하루 1회 캐시.
- `scripts/options_flow.py` — MarketData.app 옵션 체인 수급(만기목록 → 대표 월물 1개 체인, PCR·평균 IV, 하루 52크레딧 예산·1일 캐시·키 없음 폴백).
- `scripts/freshness.py` — 기준일(as_of) 신선도 공통 판정: 미국 거래일(주말·NYSE 공휴일 제외) 기준 3거래일 초과 시 stale. 파생·크래시(보정 제외)·미니앱 스냅샷 폴백에 적용.
- `data/forecast_history.json` — `data_asof` 별 일일 기준점 스냅샷(섹터 날씨·기대수익률·교차 지표).
- `public/` — PWA 정적 파일(`index.html`, `manifest.json`, `sw.js`, 아이콘, `data/` 사본). Cloudflare Pages direct upload 대상.

### `data/sectors.json` 섹터 스키마

```jsonc
{
  "id": "semiconductors", "name": "반도체·장비", "icon": "🧠", "primary": "SMH", "tickers": ["SMH","SOXX","NVDA","AVGO","TSM"],
  "smart_money": {"insider": {...}, "flow": {...}, "earnings": {...}, "analyst": {...}, "options": {"symbol": "SMH", "pcr_oi": 1.385, "avg_iv_pct": 46.8, "tone": "bear", "expiration": "2027-01-15", ...}, "tickers": {...}},
  "weather": {
    "score": 62, "source": "ai", "tier": 4, "emoji": "☀️", "label": "☀️ 맑음/강세",
    "summary": "☀️ 맑음(회복 초입) — …",
    "breakdown": {"fundamental": 85, "momentum": 42, "news_sentiment": 60},
    "computed": {"score": 63.9, "fundamental": 94.2, "momentum": 43.7, "news_sentiment": 50.0},  // 스크립트 자동 계산값
    "ai": {"score": 62, "summary": "…", "breakdown": {…}}                                // AI 보정(없으면 computed 사용)
  },
  "past":   {"return_1y_pct": 39.16, "return_6m_pct": -29.65, "return_1m_pct": 2.41, "high_52w": 668.91, "low_52w": 346.17, "drawdown_52w_pct": -29.65},
  "present":{"price": 470.61, "rsi14": 53.8, "dist_ma150_pct": -15.0, "dist_ma300_pct": -1.18, "vs_ma150": "▼", "vs_ma300": "▼", "trailing_pe": 30.6},
  "future": {"forward_pe": 12.1, "trailing_pe_avg": 26.6, "eps_growth_pct": 87.0, "revenue_growth_pct": 83.6, "target_upside_pct": 53.0},
  "notes":  {"past": "…", "present": "…", "future": "…"},                 // AI — 숫자 해석 한 줄
  "assets": [ {"symbol":"NVDA","name":"NVIDIA Corporation","price":141.22,"change_1d_pct":2.5,"change_1y_pct":-17.06,"rsi14":46.1,"dist_ma150_pct":-29.54,"vs_ma150":"▼","trailing_pe":14.8,"forward_pe":8.5,"target_upside_pct":63.7,…} ],
  "news":   [ {"title":"…","source":"…","published":"2026-12-19T05:24+09:00","url":"https://…","surface":"호재","impact":"미묘한 호재","nuance":"…"} ],  // AI — 8~9건 해석
  "raw_news":[ {"title":"…","link":"https://…","source":"…","published":"…","published_utc":"…","lang":"en","trust":"trusted|standard"} ],                                      // RSS 원문 (최대 36건, 노이즈 필터 통과분)
  "raw_news_meta":{ "collected":40,"kept":22,"filtered_out":18,"filtered_old":0,"filtered_low_trust":11,"filtered_clickbait":2,"filtered_duplicate":3,"over_limit":2,"fallback_used":false }, // 노이즈 필터 통계
  "outlook": {"horizon":"향후 1~3개월","summary":"…","catalysts":[…],"risks":[…],"levels":[…]},  // AI
  "ai_updated_at": "2026-12-19T20:30:00+09:00"
}
```

### 날씨 점수 계산 (스크립트 자동 계산 `computed`)

- **펀더멘탈(0~100)**: 목표가 여력(중간값) 25 + EPS 성장 25 + 매출 성장 20 + 트레일링 PER 15 + 선행/트레일링 PER 개선 15 (가용 항목만으로 정규화). PER은 5~250배만 유효값으로 사용, 집계는 중간값(median).
- **수급·모멘텀(0~100)**: 150일선 위치(25) + 300일선 위(10) + 150>300일선 정배열(10) + RSI(15) + 1년 수익률(25) + 6개월 수익률(15), RSI 78+ 과열 감점.
- **뉴스 심리(0~100)**: AI 해석 뉴스의 `impact` 가중 평균(실질 호재 +2, 미묘한 호재 +1.2, 표면 악재→선반영 +0.6, 중립 0, 표면 호재→과열주의 −0.4, 미묘한 악재 −1.2, 실질 악재 −2).
- **종합 온도** = 펀더멘탈×0.35 + 모멘텀×0.35 + 뉴스 심리×0.30 → `weather.ai.score`가 있으면 AI 보정값이 표시·티어에 사용된다.

## AI 일일 업그레이드 (Pickle 예약 작업)

매일 새 `raw_news`를 읽고 `data/ai_overlay.json`을 갱신한다.

1. `data/ai_overlay.json`에서 섹터별 `raw_news`(또는 `data/sectors.json`)의 최신 헤드라인 확인
2. `news`: 5~9건 선정 — `title, source, published, url`(원문 링크 그대로), `surface`(호재/악재/중립), `impact`(아래 7종 중 하나), `nuance`(한국어 1~2줄 속뜻)
   - impact 허용값: `실질 호재`, `미묘한 호재`, `표면 악재 → 선반영/중립`, `중립`, `표면 호재 → 단기 과열 주의`, `미묘한 악재`, `실질 악재`
3. `weather_ai`: `score`(0~100), `breakdown {fundamental, momentum, news_sentiment}`, `summary`(첫 단어는 티어 이모지·라벨과 일치: 0~20 ⛈️, 21~40 🌧️, 41~60 ⛅, 61~80 ☀️, 81~100 🔥)
4. `outlook`: `summary`, `catalysts[]`, `risks[]`, `levels[]`, `notes {past, present, future}`
5. `updated_at` 갱신 후 `python scripts/update_data.py` 실행 → `data/sectors.json`·`public/data/` 반영 → commit/push(또는 Pages 배포)

## 로컬 실행

```bash
pip install -r requirements.txt
python scripts/update_data.py          # 데이터 갱신 (약 40초)
python -m http.server -d public 8080   # http://localhost:8080
```

## 배포

```bash
CLOUDFLARE_API_TOKEN=... python3 scripts/deploy_pages.py "커밋 메시지"
```

- Cloudflare Pages 프로젝트 `prophet` → 실제 주소 **https://prophet-383.pages.dev** (`prophet.pages.dev`는 pages.dev 전역에서 이미 사용 중이라 `-383` 서브도메인이 자동 배정됨)
- GitHub Actions `.github/workflows/daily-update.yml`이 매일 07:30·18:30 KST에 데이터 갱신 → 커밋 → (저장소 시크릿 `CLOUDFLARE_API_TOKEN`이 있으면) Pages 자동 배포.

## 출처·면책

- 시세·기술지표·밸류에이션·애널리스트 전망: Yahoo Finance (yfinance). 무료 데이터로 15~20분 지연될 수 있음.
- 뉴스 헤드라인: Google News RSS(영문·국문).
- 뉴스 해석·날씨 보정·전망은 참고용이며 투자 권유가 아닙니다.
