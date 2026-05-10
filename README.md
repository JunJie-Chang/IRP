# Interest Rate Parity (IRP) Verification Framework

實作 **拋補利率平價（CIP）** 與 **未拋補利率平價（UIP）** 的完整驗證框架，涵蓋三組主要貨幣對（USD/TWD、USD/JPY、EUR/USD），時間範圍 2015 年至今。

---

## 1. 理論背景

### 1.1 Covered Interest Rate Parity (CIP)

無套利條件下，遠期匯率必須剛好抵消利差：

$$F = S \cdot \frac{1 + i_d \cdot t}{1 + i_f \cdot t}$$

其中：

- `S` = 即期匯率（國內幣 / 國外幣）
- `F` = 遠期匯率
- `i_d`, `i_f` = 報價國（domestic）與基準國（foreign）短期利率（年化）
- `t` = 期間長度，本框架取 `t = 90/360`

CIP 偏差定義為「公式隱含遠期升貼水 − 利差」，理論上為 0。

### 1.2 Uncovered Interest Rate Parity (UIP)

UIP 假設不做遠期鎖定的情況下，**未來實際匯率變動**會剛好等於利差：

$$\Delta S_{t \to t+90} = \alpha + \beta \cdot (i_d - i_f) \cdot t + \varepsilon$$

UIP 成立的判據：
- `β ≈ 1` 且 `α ≈ 0` ⇒ 利差能完全解釋未來匯率變動
- `β` 顯著 < 1 或 < 0 ⇒ **Forward Premium Puzzle**（遠期升貼水之謎），UIP 失效

---

## 2. 資料來源與型態

| 項目 | 來源 | 代碼 / 表名 | 原始頻率 | 單位 | 期間 |
|---|---|---|---|---|---|
| USD/TWD 即期 | yfinance | `TWD=X` | 日 | TWD per USD（直接報價） | 2015-01 ~ 今 |
| USD/JPY 即期 | yfinance | `JPY=X` | 日 | JPY per USD（直接報價） | 2015-01 ~ 今 |
| EUR/USD 即期 | yfinance | `EURUSD=X` | 日 | USD per EUR（**間接報價**） | 2015-01 ~ 今 |
| 美國 3M 利率 | FRED | `DTB3` | 日 | 年化 % | 2015-01 ~ 今 |
| 日本短期利率 | FRED | `IRSTCI01JPM156N` | **月** | 年化 % | 2015-01 ~ 今 |
| 歐元 3M 拆款 | FRED | `IR3TIB01EZM156N` | **月** | 年化 % | 2015-01 ~ 今 |
| 台灣短期利率 | TEJ Pro | 初級 CP2 90 天期 | **月** | 年化 % | 2015-01 ~ 今 |

> 所有利率均為**年化百分比**（1.85 = 1.85%）；計算期間化利率時統一除以 360。

### 2.1 為什麼這樣選資料

**FRED 序列代碼變更說明（與原始需求差異）：**

| 原指定 | 實際採用 | 原因 |
|---|---|---|
| `EURONTD3M`（歐元 3M）| `IR3TIB01EZM156N` | FRED 上不存在原代碼（HTTP 404） |
| `INTDSRJPM193N`（日本）| `IRSTCI01JPM156N` | 原序列已於 2017-04 停更；改用 OECD Call Money |
| `INTDSRTWA01STQ`（台灣）| TEJ 初級 CP2 90D | FRED 沒有任何台灣短期利率序列（IMF IFS 不收錄非會員國），改由 TEJ Pro 取得 |

**台灣端為什麼用 CP2 不用 CP1：**
- **CP1**（第一類商業本票）= 自償性、無金融機構保證 → 含**信用利差**
- **CP2**（第二類商業本票）= 融資性、需金融機構保證 → 信用近似銀行
- IRP 公式假設無信用風險，CP2 才是合理選擇

**EUR/USD 的報價方向**：yfinance `EURUSD=X` 報的是「1 EUR = 多少 USD」，所以 `i_d` 套用歐元端利率、`i_f` 套用美元端利率，與另外兩組相反。

---

## 3. 資料處理流程

```
┌─────────────────────┐
│  yfinance 日頻收盤  │ ──┐
└─────────────────────┘   │
                          ├─→ 以 yfinance 交易日索引為基準 ─→ CIP / UIP 計算
┌─────────────────────┐   │
│  FRED DTB3 (日頻)   │ ──┤
└─────────────────────┘   │      forward-fill 對齊到交易日
                          │
┌─────────────────────┐   │
│  FRED 月頻利率      │ ──┤      時間軸線性插值至日頻
│  (JP / EUR)         │   │      → 再 forward-fill 對齊
└─────────────────────┘   │
                          │
┌─────────────────────┐   │
│  TEJ 月頻 CP2 90D   │ ──┘      讀 xlsx → 時間軸線性插值 → 對齊
└─────────────────────┘
```

關鍵步驟：

1. **欄位對應**：TEJ xlsx 第一列為 metadata，從第二列開始才是真正的表頭（`日期`、`初級ＣＰ１－90天期`、`初級ＣＰ２－90天期`）— 讀檔時用 `header=1`
2. **月頻 → 日頻**：TEJ 與 FRED 月頻利率以 `pd.DatetimeIndex.interpolate(method='time')` 線性插值，再 forward/back-fill 補齊邊界
3. **缺失值處理**：所有資料以 `dropna()` 清理；對齊後仍 NaN 的列以 `ffill().bfill()` 補
4. **CIP 計算**：`F_implied = S × (1 + i_d/100·t) / (1 + i_f/100·t)`，t = 90/360
5. **UIP 計算**：`%ΔS = (S_{t+63BD} / S_t − 1) × 100`，63 個交易日 ≈ 90 日曆日
6. **OLS 迴歸**：`scipy.stats.linregress`，輸出 α、β、R²、p-value、標準誤

---

## 4. 數據驗證結論

### 4.1 CIP 公式內部一致性

| 配對 | 偏差均值 | 偏差標準差 | 偏差絕對值中位數 | 結論 |
|---|---|---|---|---|
| USD/TWD | −0.0008% | 0.0017% | 0.0009% | ≈ 0 ✅ |
| USD/JPY | −0.0001% | 0.0004% | 0.0000% | ≈ 0 ✅ |
| EUR/USD | +0.0022% | 0.0020% | 0.0019% | ≈ 0 ✅ |

三組 CIP 偏差均落在 **basis point 級別**，符合理論預期（≈ 0）。

> ⚠️ **重要說明**：本框架計算的是「公式隱含遠期升貼水 − 利差」，由於兩者來自相同 `i_d / i_f`，差異僅為 `(1 + i·t)` 比值的高階非線性項，**並不是真正的市場 CIP 違反偵測**。要做後者需引入**實際市場成交的遠期匯率**（NDF 或 forward points），目前資料源不含。本實作嚴格遵循需求主幹給的公式定義。

### 4.2 UIP 統計檢定（90 BD horizon）

```
%ΔS_{t→t+90BD} = α + β · (i_d − i_f) · t + ε
```

| 配對 | α | β | R² | p-value | 判定 |
|---|---|---|---|---|---|
| USD/TWD | −0.029 | **+0.53** ± 0.13 | 0.006 | 6e-5 | β 顯著為正但遠低於 1 → 部分支持 UIP |
| USD/JPY | +0.643 | +0.16 ± 0.19 | 0.000 | 0.40 | β 不顯著 → 無法拒絕也無法支持 UIP |
| EUR/USD | −0.071 | **−0.64** ± 0.35 | 0.001 | 0.07 | β 為負值 → **Forward Premium Puzzle 跡象** |

**核心發現：**

1. **EUR/USD 的負 β** 完全重現 Fama (1984) 提出的 **遠期升貼水之謎** — 高利差貨幣傾向**升值**而非貶值
2. **USD/JPY 的不顯著 β** 反映日圓利差套利交易（carry trade）長期盛行：高美日利差期間日圓持續貶值，違反 UIP 預期
3. **三組 R² 全部 < 1%**：利差幾乎無法解釋短中期匯率變動。這是學界共識 — 短期匯率主要被風險溢酬、資金流動、避險需求驅動，而非利差

**整體結論：CIP 在公式層次嚴格成立；UIP 在實證資料上系統性失敗，與過去四十年的外匯文獻一致。**

---

## 5. 安裝與執行

### 5.1 環境

```bash
python3 -m venv venv
source venv/bin/activate
pip install yfinance "pandas<2.3" pandas_datareader numpy matplotlib scipy openpyxl setuptools
```

> Python 3.12+ 需另裝 `setuptools`（提供已被移除的 `distutils`），且 `pandas` 須鎖在 `<2.3` 以相容 `pandas_datareader 0.10.0`。

### 5.2 取得 TEJ 資料（必要）

TEJ 資料受授權保護，**不可發佈在 repo 中**。每位使用者須自行從 TEJ Pro 取得：

- 表：貨幣市場 → 初級市場 → 商業本票
- 欄位：**初級 CP2 90 天期**（`初級ＣＰ２－90天期`）
- 期間：2015-01 ~ 今
- 頻率：月頻（月底值或月平均皆可）
- 存檔位置：`data/tw_rate.xlsx`

xlsx 結構（第一列為 metadata，第二列為實際表頭）：

```
列 1: Y9999 貨幣市場--<dates...>
列 2: 日期 | 初級ＣＰ１－90天期 | 初級ＣＰ２－90天期
列 3+: 2015/01/30 | <CP1 rate> | <CP2 rate>
       ...
```

### 5.3 執行

```bash
python irp_analysis.py
```

輸出：

- 主控台印出 CIP / UIP 統計摘要
- `output/irp_results.png` — 2×2 子圖（即期匯率、CIP 偏差、UIP 散點、利差時間序列）

---

## 6. 限制與未來擴充

| 限制 | 說明 | 改善路徑 |
|---|---|---|
| CIP 為公式內驗證、非市場違反偵測 | 缺實際遠期匯率報價 | 串 NDF / FX forward points（Bloomberg 或 TEJ NDF 表） |
| 台灣端僅有月頻資料 | TEJ Pro 介面對日頻匯出有筆數限制 | 改用 TEJ API（`tejapi`）抓日頻 TAIBOR 3M |
| 資料粒度不對稱 | 美國日頻、其他三國月頻插值 | 同上 |
| UIP 採用一階 OLS | 未處理重疊觀察的自相關 | Newey-West HAC 標準誤 |
| 未做事件分析 | 圖中只標示重大事件位置 | 可加 GFC、COVID、升息週期的子樣本 β 比較 |
