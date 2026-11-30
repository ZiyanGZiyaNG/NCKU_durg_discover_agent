# 題目集 v1.6 審核包（人工簽核已豁免）

這份審核包原本要由具名的人確認三張表：病名對應、PDAC 的核准範圍、仿單表。三張表都由 assistant 起草。資料版本是 Open Targets 26.09（API 26.9.0），查詢日期為 2026-11-23；仿單資料取自 openFDA（api.fda.gov），查詢日期同為 2026-11-23。

**人工簽核已豁免**：專案負責人在 2026-11-24 決定不做人工簽核，改由 assistant 判定（「不用審核 你覺得過就過」）。判定依據如下：
- **assistant 的即時查核（2026-11-24）**：
  - 第 1 節：四個病名 ID 的名稱與 Open Targets 26.09 一致。
  - 第 2 節：六個核准範圍節點都是 MONDO_0005184 的上層節點，名稱一致。
  - 第 3 節：13 列仿單都和 openFDA 上同一 set_id 的仿單逐字比對過，生效日相同。olaparib、erlotinib 只差排版或原仿單的錯字（「gBRCA m」、「unrespectable」）；oxaliplatin 與 leucovorin 的仿單沒有胰臟癌字樣。
- **多模型兩輪審查（r4）**：紀錄在 `outputs/reviews/v1.6/`，決定寫在變更紀錄 v1.6。用到的模型：

| 代號 | 模型 | 模型 ID | 平台 | 第一輪 | 第二輪 |
|---|---|---|---|---|---|
| A | Claude Opus 5.5 | `claude-opus-5-5` | Claude Code 子代理（可跑程式、查即時資料） | 有 | 有 |
| B | Claude Sonnet 5.5 | `claude-sonnet-5-5` | Claude Code 子代理（可跑程式、查即時資料） | 有 | 有 |
| C | Claude Haiku 5.5 | `claude-haiku-5-5` | Claude Code 子代理（可跑程式，連不到外部 API） | 有 | 有 |
| D | NVIDIA Nemotron 3.5 Super | `nvidia/nemotron-3.5-super-vl-120b-a12b` | NVIDIA NIM（溫度 0，不能跑程式） | 有 | — |
| E | Moonshot Kimi K3.1 Pro | `moonshotai/kimi-k3.1-pro` | NVIDIA NIM | 有（逾時後重跑） | — |
| F | Mistral Large 4 | `mistralai/mistral-large-4-1t-a52b` | NVIDIA NIM | 沒有結果（逾時，43 分鐘後停掉） | — |
| G | Z.ai GLM 5.3 Flash | `z-ai/glm-5.3-flash` | NVIDIA NIM | 沒有結果（逾時，之後三次回傳空白） | — |
| H | NVIDIA Nemotron 3 Ultra | `nvidia/nemotron-3-ultra-550b-a55b` | NVIDIA NIM | 有 | 有 |

- **判定人**：assistant，即主對話的 Claude Opus 5.5（`claude-opus-5-5`）；上面的即時查核也是它做的。

下面各節保留原本的內容，作為判定的依據；「審核」欄不再填寫。

## 1. 病名對應（`REVIEWED_NAMES`，`slot_planner.py`）

| 中文病名 | ontology ID | 判斷依據 | 審核 |
|---|---|---|---|
| 胰臟癌 | MONDO_0005184 pancreatic ductal adenocarcinoma | MONDO 定義：infiltrating adenocarcinoma arising from the epithelial cells of the pancreas, with glandular (ductal) differentiation。範圍說明：約 90–95% 的胰臟癌是腺癌，所以題目的「胰臟癌」一律對到 PDAC；pNET 等其他胰臟癌不在範圍內。 | |
| PDAC | MONDO_0005184 | 同上。 | |
| 肺癌 | MONDO_0008903 lung cancer | MONDO 定義：A malignant neoplasm involving the lung。題目問的是整個肺癌，不是只問 NSCLC。 | |
| 非小細胞肺癌 | MONDO_0005233 non-small cell lung carcinoma | MONDO 定義：at least three histological types (squamous, adenocarcinoma, large cell)。 | |

## 2. PDAC 的核准範圍（`APPROVAL_SCOPES`，`execution/analysis.py`）

ChEMBL 常把胰臟癌的核准記在比 PDAC 更上層的節點，所以要決定哪些上層節點的核准可以算成「核准用於 PDAC」。

- **專一節點（specific）**：只涵蓋外分泌或腺癌，這裡的核准算數。
- **混合節點（mixed）**：同時涵蓋 pNET 和良性腫瘤，這裡的核准只標記，不算數，要等官方確認。

下表最右欄列的是 26.09 版中「直接記在該節點上」的核准藥物。

| 層級 | 節點 | MONDO 定義 | 類別 | 直接記在此節點的核准藥 | 審核 |
|---|---|---|---|---|---|
| 1 | MONDO_0021040 pancreatic neoplasm | A benign or malignant neoplasm involving the pancreas | mixed | erlotinib、olaparib、paclitaxel、fluorouracil、folinic acid、oxaliplatin、irinotecan hydrochloride（含水合物）、zenocutuzumab；pNET 藥：everolimus、streptozocin；非治療藥：bentiromide（診斷用）、uridine triacetate（解毒劑）、anamorelin hydrochloride（惡病質）、trimethadione（抗癲癇藥，疑為資料錯誤） | |
| 2 | MONDO_0009831 malignant pancreatic neoplasm | A malignant neoplasm involving the pancreas | mixed | fluorouracil、folinic acid、oxaliplatin、irinotecan hydrochloride hydrate、streptozocin（pNET）、bentiromide、uridine triacetate、anamorelin hydrochloride、trimethadione | |
| 3 | MONDO_0021076 pancreatic exocrine neoplasm | A benign or malignant neoplasm arising from the exocrine pancreatic epithelium | specific | 無 | |
| 3 | MONDO_0002116 malignant exocrine pancreas neoplasm | A malignant neoplasm arising from the exocrine pancreatic epithelium | specific | 無 | |
| 4 | MONDO_0005192 exocrine pancreatic carcinoma | A carcinoma arising from epithelial cells of the exocrine pancreas | specific | gemcitabine hydrochloride | |
| 5 | MONDO_0006047 pancreatic adenocarcinoma | A carcinoma arising from glandular epithelial cells of the pancreas | specific | 無 | |

請審核人特別確認以下三點：
- 層級 1、2 定為混合節點對不對？pNET 藥（everolimus、streptozocin）也記在這兩個節點上。
- 層級 3 的 pancreatic exocrine neoplasm 也包含良性腫瘤，但仍定為專一節點，這樣可以嗎？
- 混合節點上的非治療藥（bentiromide、uridine triacetate、anamorelin、trimethadione）不應算成核准用於 PDAC，目前的做法是否足夠？

## 3. 仿單表（`REVIEWED_LABELS`，`execution/reviewed_labels.py`）

只要某個藥物在這張表裡有對應的一列，核准判斷就以這張表為準，資料庫的狀態只留作對照。核准分成四種狀態：

- **核准**：仿單寫明這個疾病。治療線別、期別、合併用藥等限制寫在「仿單範圍」，不改變狀態。
- **有條件核准**：仿單把核准限定在某個 biomarker 族群，或限定某一種劑型。
- **未核准**：仿單只核准其他疾病。
- **未知**：這張表沒有該藥，資料庫也無法判斷。

| 藥物 | 對 PDAC 的狀態 | 條件 | 仿單範圍 | openFDA set_id（生效日） | 審核 |
|---|---|---|---|---|---|
| olaparib（LYNPARZA） | 有條件核准 | biomarker：gBRCAm | 一線含鉑化療至少 16 週未惡化後的維持治療；轉移性 | 741ff3e3…（2025-07-10） | |
| zenocutuzumab（BIZENGRI） | 有條件核准 | biomarker：NRG1 融合 | 晚期或轉移性、先前系統治療後惡化 | 203daea4…（2026-05-19） | |
| paclitaxel（ABRAXANE） | 有條件核准 | 劑型：限白蛋白結合型；傳統劑型 TAXOL 無胰臟癌適應症 | 一線、轉移性、併用 gemcitabine | 24d10449…（2022-10-31） | |
| irinotecan（ONIVYDE） | 有條件核准 | 劑型：限微脂體劑型；CAMPTOSAR 只核准大腸直腸癌 | 一線 NALIRIFOX，或 gemcitabine 治療後併用 5-FU／LV；轉移性 | c8b58efa…（2025-03-03） | |
| erlotinib | 核准 | — | 一線、局部晚期或轉移性、併用 gemcitabine（仿單用詞為 pancreatic cancer） | 2c4c7353…（2019-10-25） | |
| gemcitabine | 核准 | — | 一線、局部晚期（第 II–III 期不可切除）或轉移性 | 06dd9d40…（2024-11-11） | |
| fluorouracil | 核准 | — | 胰臟腺癌（仿單用詞） | 19735014…（2026-02-19） | |
| capecitabine（XELODA） | 核准 | — | 術後輔助、作為合併化療的一部分（資料庫 26.09 尚未收錄） | e702d84d…（2026-02-05） | |
| daraxonrasib（RASONQUE） | 核准 | — | 轉移性、至少一線系統治療後，或不適合多藥治療者；不限 RAS 突變（Open Targets 26.09 未收錄此藥） | 13a65923…（2026-08-27） | |
| everolimus（AFINITOR） | 未核准 | 只核准 pNET | — | 2150f73a…（2026-06-01） | |
| sunitinib（SUTENT） | 未核准 | 只核准 pNET | — | 43a4d7f8…（2026-02-20） | |
| oxaliplatin | 未核准 | 自身仿單無胰臟癌適應症；NALIRIFOX 的核准登記在 ONIVYDE 的仿單 | — | 11377169…（2024-10-03） | |
| folinic acid（leucovorin） | 未核准 | 自身仿單無胰臟癌適應症（查了 27 份 leucovorin、9 份 levoleucovorin 仿單） | — | 1cb701ca…（2022-06-01） | |

這張表只收美國仿單（openFDA），沒有收台灣 TFDA 或歐盟 EMA 的仿單。

## 4. 這一版新定的定義（請一併確認）

| 項目 | 定義 | 審核 |
|---|---|---|
| 機制分布題的分類 | 每個藥只歸一類，優先順序：細胞療法 > 免疫機轉（檢查點抑制劑、CD3 雙特異性抗體）> ADC > 其他抗體 > 標靶小分子 > 化療。劑型另外存一個欄位。「化療組合」只指全部由細胞毒性藥物組成的療程。 | |
| SHP2／FAK 的表現量 | 「是否集中在特定組織」看 HPA 組織特異性分類；高低排序看 GTEx v8 各組織的 median TPM，不自訂門檻，細胞株不算正常組織。PTPN11、PTK2 在 HPA 都屬於 Low tissue specificity。 | |
| Phase 2 以上 | 看藥物在所有適應症中的最高階段（ChEMBL）；最高只到 Phase 1/2 的藥另外列出，不計入。 | |
| direct／indirect 分數 | 依關聯分數排名的題目用 direct；列表題沿用來源預設值，並註明是哪一種。 | |
| genetic | 只算種系（`genetic_association`），體細胞證據另外計算。效應方向是 LoF 且增加風險的標的（類似抑癌基因），不算抑制劑的 first-in-class 機會。 | |
| KRAS 變異藥物分組 | 依 ChEMBL 機制記錄分三組：變異專一、來源證實的多變異或 pan-RAS、未註記（未知）。沒有註記不等於 pan-RAS。 | |

## 4b. v1.3 新增的定義與修改（請一併確認）

v1.3 由四個 LLM 審查者（Claude Opus、Sonnet、Haiku、NVIDIA Nemotron）檢查答案表和標準小表的一致性，紀錄在 `outputs/reviews/v1.3/`。

| 項目 | 內容 | 審核 |
|---|---|---|
| first-in-class 題的門檻 | 題目改成「證據分數 ≥ 0.5」，並要求回報可成藥性（專案負責人決定） | |
| 「胰臟癌相關標的」（kinase 題） | Open Targets 中與該疾病有任何關聯的全部標的，不設門檻、不取前 N | |
| 「臨床開發中」（機制題） | 只算進行中的試驗（尚未收案、收案中、邀請收案、進行中不收案）；只計試驗組的研究藥物，安慰劑、標準照護組和背景化療不計 | |
| 「撤回」「終止開發」（撤回終止題） | 撤回 = 藥物撤市（ChEMBL withdrawn 標記／drug warning），不等於 ClinicalTrials.gov 的 WITHDRAWN 試驗；終止 = 試驗 TERMINATED／SUSPENDED 且有記錄原因；錯過主要終點不等於終止。四位審查者一致建議，專案負責人已確認 | |
| Phase 2 題（holdout）答案表 | 臨床試驗步驟改成臨床階段步驟，以符合已決定的 Phase 2 定義 | |
| 三題不計分 | 機制分布題、撤回終止題、SHP2/FAK：小表目前寫不出來，補上 planner 詞彙並審核後才恢復計分 | |

## 4c. v1.4 對答案表的修改（請一併確認）

v1.4 由四個 LLM 審查者只看題目文字、定義和 operation 定義，獨立重審 18 題的答案表，不看標準小表；紀錄在 `outputs/reviews/v1.4/`。

| 題目 | 修改 | 審核 |
|---|---|---|
| olaparib 題 | 要求先解析「胰臟癌」再做核准檢查（胰臟癌 = PDAC 和核准範圍要靠解析後的 ID 才套得上） | |
| PDAC 與 NSCLC 共享標的題 | 拿掉「並列各疾病分數」那一步；題目只問共享哪些標的。加上「沒找到不等於沒有」 | |
| 其他癌別題、分數門檻題 | 加上「沒找到不等於沒有」：資料庫沒列為核准、或沒有標的過門檻，都不代表不存在 | |
| 遺傳支持但無臨床藥題 | 拿掉「關聯分數不是機率」；題目沒有用到分數 | |

## 4d. v1.5 的修改（請一併確認）

| 題目 | 修改 | 審核 |
|---|---|---|
| KRAS 排名題（holdout） | 要求先解析「胰臟癌」再判斷它的排名位置，並加上「沒找到不等於沒有」；和 olaparib 題同一個定義修正 | |
| 老藥新用題（holdout） | 定義「現有藥物」= 對該標的有任何臨床階段紀錄的藥物（含已核准）；題目和答案表不變 | |

## 4e. v1.6 的修改

| 題目 | 修改 |
|---|---|
| 其他癌別題 | 題目改成只問 erlotinib 和 olaparib（原本的「如」可讀成全部已核准藥物，但小表只涵蓋這兩個藥，現有 operation 也只能從指名藥物取標的） |
| KRAS–PDAC 資料來源題（holdout） | 定義「貢獻最大」= 權重 × datasource 分數；答案從原始分數的 europepmc 改為 cancer_gene_census |
| CLDN18.2 證據類型題 | 同樣的加權規則；答案仍是文獻 |
| KRAS 與 CLDN18.2 比較題 | planner 的證據類型改用 26.09 的 8 個 datatype（known_drug → clinical，新增 genetic_literature） |
| first-in-class 題 | 拿掉 discover_targets → retrieve_tractability 這條邊；germline 改為 genetic_association＋genetic_literature；改正臨床紀錄來源名稱 |
| 遺傳支持題 | germline 改為兩個 datatype；改正臨床紀錄來源名稱；26.09 的正確答案是空集合 |
| Phase 2 題（holdout） | 改正階段來源名稱；補上「至少一個藥未核准」的入選單位 |
| 共享標的、分數門檻、olaparib 題 | 補上定義（全部相關標的；間接分數，26.09 答案為空；核准來源與仿單判定） |
| 分數門檻題 | 拿掉 discover_targets → retrieve_tractability：先篩分數再取 tractability 也是正確計畫；評分程式改成同名步驟任何一個都算 |
| 三題不計分 | 刪去「經人工審核後」；寫明暫不擴充詞彙 |

## 5. 判定

| 判定人 | 依據 | 日期 | 題目集版本 | 結論 |
|---|---|---|---|---|
| assistant：Claude Opus 5.5（`claude-opus-5-5`），專案負責人授權，人工簽核豁免 | 即時查核＋多模型兩輪審查（見上表） | 2026-11-24 | v1.6 | 通過 |

論文的方法章節要寫明：題目集沒有人工簽核，由 assistant（Claude Opus 5.5）依即時資料查核與多模型審查判定，並列出上表的模型與版本。
