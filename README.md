# 🔮 예언자 (Prophet)

마치 예언자처럼 세계의 모든 뉴스를 취합해 **15개 글로벌 섹터**의 **과거·현재·미래 펀더멘탈**을 추적하고, **공포/과열 게이지와 5단계 날씨**로 표현하는 PWA입니다.

- **라이브**: https://prophet-383.pages.dev
- **저장소**: https://github.com/tommyoon007/prophet
- **구성**: 정적 PWA(`public/` — Cloudflare Pages) + Python 데이터 파이프라인(`scripts/update_data.py`) + GitHub Actions 하루 2회 자동 갱신(`.github/workflows/daily-update.yml`)

## 15개 섹터 (GICS 11개 + 거시 + 반도체·AI + 크립토 + 한국)

| # | 섹터 | id | 대표 지표(차트) | 구성 종목 |
|---|------|----|------|-----------|
| 1 | 🌍 거시·글로벌 | `macro` | SPY | SPY, ^TNX, CL=F, ^VIX, DX-Y.NYB |
| 2 | 🧠 반도체·AI | `semi-ai` | SMH | SMH, NVDA, AVGO, TSM |
| 3 | 💻 IT·소프트웨어 | `tech` | XLK | XLK, MSFT, AAPL, PLTR |
| 4 | 📡 미디어·통신 | `comm` | XLC | XLC, META, GOOGL, DIS |
| 5 | 🛍️ 경기소비재 | `cons-disc` | XLY | XLY, AMZN, TSLA |
| 6 | 🛒 필수소비재 | `cons-stap` | XLP | XLP, WMT, COST, PG |
| 7 | 🏦 금융·은행 | `finance` | XLF | XLF, JPM, BRK-B |
| 8 | 🧬 헬스케어·바이오 | `healthcare` | XLV | XLV, LLY, UNH |
| 9 | 🏗️ 산업재·방산 | `industrial` | XLI | XLI, ITA, CAT, GE |
| 10 | 🛢️ 에너지·원유 | `energy` | XLE | XLE, XOM, OXY, CL=F |
| 11 | ⛏️ 소재·핵심광물 | `materials` | XLB | XLB, REMX, MP, FCX |
| 12 | ⚡ 유틸리티·전력 | `utilities` | XLU | XLU, CEG, VST, NEE |
| 13 | 🏢 부동산·리츠 | `realestate` | XLRE | XLRE, VNQ, MORT |
| 14 | 🪙 비트코인·크립토 | `crypto` | BTC-USD | IBIT, BTC-USD, MSTR, COIN |
| 15 | 🇰🇷 한국 증시 | `korea` | ^KS11 | ^KS11, ^KQ11, 005930.KS, 000660.KS |

## 화면 구성

- **🗺️ 전체 요약 (전 섹터 기상판)**: 15개 섹터의 날씨 카드 그리드(온도·5단계 게이지·한 줄 요약·대표 1일 등락). 기본 화면이며, 마지막으로 본 섹터는 `localStorage("prophet:sector")`에 저장되어 새로고침 후에도 유지됩니다.
- **섹터 상세 4단 구성**
  1. **오늘의 기상예보**: 0~100 온도 + 5단계 게이지(⛈️ 0~20 태풍/극단 공포 → 🌧️ 21~40 흐림/불안 → ⛅ 41~60 구름조금/중립 → ☀️ 61~80 맑음/강세 → 🔥 81~100 폭염/과열 주의) + 펀더멘탈/수급·모멘텀/뉴스 심리 3개 서브 점수.
  2. **펀더멘털 추적**: 1년 가격 + 150일·300일 이동평균선 SVG 차트(터치/호버 툴팁, 1년/6개월/3개월) + **향후 약 3개월(60거래일) 미래 예상 구간**(반 채도 점선 투영·±1σ 밴드·배경 음영, 축 라벨 `현재`/`예상`), 과거(1년·6개월·1개월 수익률, 52주 고저, 고점 대비)·현재(현재가, RSI14, 150/300선 이격, 트레일링 PER)·미래(선행 PER, EPS·매출 성장 전망, 목표가 여력) + 구성 종목 카드. 미래 예상은 `future.target_upside_pct`(애널리스트 12개월 목표가 여력을 3개월 비례 환산)가 없는 섹터는 기상 점수·최근 3개월 추세로 추정하며, 밴드는 최근 1년 일간 변동성 ±1σ.
  3. **세계 뉴스 취합 & 미묘한 호재·악재 해석**: 표면 라벨(호재/악재/중립) → **미묘한 속뜻**(실질 호재, 미묘한 호재, 표면 악재→선반영/중립, 표면 호재→단기 과열 주의, 미묘한 악재, 실질 악재)과 한국어 해설, 출처·KST 시각·원문 링크. 접었다 펼 수 있는 RSS 원문 헤드라인(`raw_news`)도 함께 표시.
  4. **미래 1~3개월 기상 전망**: 요약 + 상승 촉매 / 리스크 / 지켜볼 레벨.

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
- `public/` — PWA 정적 파일(`index.html`, `manifest.json`, `sw.js`, 아이콘, `data/` 사본). Cloudflare Pages direct upload 대상.

### `data/sectors.json` 섹터 스키마

```jsonc
{
  "id": "semi-ai", "name": "반도체·AI", "icon": "🧠", "primary": "SMH", "tickers": ["SMH","NVDA","AVGO","TSM"],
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
  "raw_news":[ {"title":"…","link":"https://…","source":"…","published":"…","published_utc":"…","lang":"en"} ],                                      // RSS 원문 (36건)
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
