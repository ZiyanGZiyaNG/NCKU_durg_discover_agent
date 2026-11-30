"""v1.6: decisions after the r4 review (8 reviewers, two rounds)."""
import json, sys
sys.path.insert(0, "/private/tmp/claude-501/-Users-ziyangziyang-Dev-ncku-drug-discovery-agent1/76bd3763-e4ab-4bf9-9c7e-fdd400190328/scratchpad")
from set_edit import PATH, apply

data = json.loads(PATH.read_text(encoding="utf-8"))
C = {c["case_id"]: c for c in data["cases"]}
R4 = "審查 r4（八位 LLM 審查者兩輪），2026-11-24"
MULTI = "Open Targets 26.09 的 Drugs and Clinical Candidates（API drugAndClinicalCandidates，取代舊的 known drugs；26.03 起臨床紀錄彙整 ClinicalTrials.gov／AACT、ChEMBL 適應症、TTD、EMA、PMDA、FDA 等來源，不只 ChEMBL）"
GERMLINE = "germline：Open Targets 的 genetic_association 與 genetic_literature 兩個 datatype（26.09 把 genomics_england 等文獻整理的種系來源放在 genetic_literature）"

def defs(case_id):
    return json.loads(json.dumps(C[case_id].get("definitions", {})))

edits = {}

# R1
d = defs("pdac_drugs_other_cancers")
d["named_drugs"] = {
    "decided": R4,
    "rule": "題目只問指名的 erlotinib 與 olaparib；「已核准用於」由 approved_for_index_disease 在已查來源確認（olaparib 為有條件核准：限 gBRCAm 轉移性胰臟腺癌的維持治療；erlotinib 仿單用詞為 pancreatic cancer）。「其他癌別」= 標的關聯的癌症類疾病，排除胰臟癌本身。",
    "why": "v1.5 寫「（如 erlotinib、olaparib）」，可讀成全部已核准藥物的舉例；但目前的 operation 只能從指名藥物取標的（retrieve_drug_targets 需要已解析的藥物），小表也只保留這兩個藥，所以題目改成只問這兩個藥。",
}
edits["pdac_drugs_other_cancers"] = {
    "question": "已核准用於治療胰臟癌的 erlotinib 和 olaparib，它們的標的還牽涉哪些其他癌別？",
    "research_intent": "確認 erlotinib、olaparib 已核准用於 PDAC，追溯它們的標靶，再找出標靶相關的其他癌別。",
    "definitions": d,
}

# R2
CONTRIB = "Open Targets 把各 datasource score 乘上權重後做 harmonic sum（26.09 預設權重：europepmc、expression_atlas 為 0.2，其餘為 1）"
d = defs("kras_pdac_datasource_contribution")
d["contribution_rule"] = {
    "decided": R4,
    "contribution": f"「哪個資料來源貢獻最大」= 對這條關聯 association score 的加權貢獻：{CONTRIB}。依「權重 × datasource score」排序，並列出原始分數與權重；不能只比原始 datasource score。",
    "score_scope": "「association score」報 Open Targets 預設的間接分數，並列直接分數，註明是哪一種。",
    "checked_2026_11_24": "KRAS–PDAC（MONDO_0005184）：間接 0.529、直接 0.406。datasource score：europepmc 0.996、cancer_gene_census 0.811（直接 0.608）、clinical_precedence 0.091、eva 0。加權後 cancer_gene_census 0.811 > europepmc 0.199 > clinical_precedence 0.091；以這組權重重算 harmonic sum 得 0.5292，與 API 相同。貢獻最大的是 cancer_gene_census；只看原始分數會誤答 europepmc。",
    "executor_gap": "rank_datasource_contributions 目前依原始分數排序，尚未加權；答案須自行加權或註明。",
}
edits["kras_pdac_datasource_contribution"] = {"definitions": d}

d = defs("cldn182_pdac_evidence_types")
d["main_evidence_rule"] = {
    "decided": R4,
    "rule": f"「主要來自」依各證據類型對 association score 的加權貢獻判定（{CONTRIB}），與 kras_pdac_datasource_contribution 相同；原始分數與權重並列。",
    "checked_2026_11_24": "CLDN18–PDAC（MONDO_0005184，間接與直接相同，0.053）：literature（europepmc 0.417）、rna_expression（expression_atlas 0.062）；沒有 somatic_mutation，也沒有 clinical 證據。兩者權重相同，答案是文獻。",
}
edits["cldn182_pdac_evidence_types"] = {"definitions": d}

# R4a facts for the comparison question
d = defs("compare_kras_cldn182_pdac")
d["evidence_types"] = {
    "decided": R4,
    "rule": "「證據類型分布」涵蓋 Open Targets 26.09 的全部 8 個 datatype：genetic_association、genetic_literature、somatic_mutation、clinical、affected_pathway、rna_expression、literature、animal_model。舊名 known_drug 已改為 clinical（datasource clinical_precedence）；planner 的 evidence_type 詞彙已同步更新。",
    "checked_2026_11_24": "KRAS–PDAC：literature 0.996、somatic_mutation 0.811、clinical 0.091、genetic_association 0；CLDN18–PDAC：literature 0.417、rna_expression 0.062。",
}
edits["compare_kras_cldn182_pdac"] = {"definitions": d}

# R3 + R4b + wording: first-in-class
c = C["pdac_first_in_class_opportunity"]
d = defs("pdac_first_in_class_opportunity")
er = d["evidence_rule"]
er["max_genetic_somatic_score"] = f"PDAC 關聯中 {GERMLINE} 與 somatic_mutation 的 datatype 分數取最大者；門檻寫在題目（≥ 0.5）"
er["no_drug"] = f"標的在 {MULTI} 沒有任何藥物紀錄；只代表查詢日在已查來源未找到"
er["threshold"] = "≥ 0.5，由專案負責人 2026-11-23 決定（Open Targets 預設的間接分數；26.09 PDAC 中 85 個標的達到，全部經由 somatic_mutation；直接分數為 74 個；≥ 0.7 只有 KRAS、TP53、CDKN2A）"
er["executor_gap"] = "executor 目前只讀 genetic_association，沒有讀 genetic_literature；26.09 PDAC 沒有任何標的在這兩個種系 datatype 有分數，答案不受影響。"
er["decided_r4"] = R4 + "：germline 改為兩個 datatype、no_drug 改正來源名稱、拿掉 discover_targets → retrieve_tractability 這條邊（可成藥性只需對候選標的回報）"
edits["pdac_first_in_class_opportunity"] = {
    "required_dependencies": [e for e in c["required_dependencies"] if e != ["discover_targets", "retrieve_tractability"]],
    "definitions": d,
}

# R4b + wording: genetic supported
d = defs("pdac_genetic_supported_without_clinical_drug")
g = d["genetic_and_clinical_rule"]
g["genetic"] = f"genetic evidence 指 {GERMLINE}；體細胞突變不算，另計"
g["entered_clinic"] = f"「藥物進入臨床」= 標的在 {MULTI} 有任何臨床階段的藥物紀錄（retrieve_clinical_stage）；沒有紀錄只代表查詢日在已查來源未找到（no_drug_claim_source_bounded_and_dated）"
g["checked_2026_11_24"] = "26.09 PDAC 沒有任何標的的 genetic_association 或 genetic_literature 分數 > 0，所以正確答案是空集合（在已查來源沒有找到，不是不存在）。"
g["executor_gap"] = "executor 目前只讀 genetic_association，沒有讀 genetic_literature；對 PDAC 答案不受影響。"
g["decided_r4"] = R4 + "：germline 改為兩個 datatype、改正臨床紀錄來源名稱"
edits["pdac_genetic_supported_without_clinical_drug"] = {
    "research_intent": "找出有遺傳證據、且在已查來源沒有任何臨床藥物紀錄的 PDAC 標靶，區分沒有與未知。",
    "definitions": d,
}

# R5
d = defs("pdac_phase2_not_approved")
p = d["phase2_rule"]
p["phase"] = "「Phase 2 以上」= 藥物在任何適應症的最高臨床階段（Open Targets drug.maximumClinicalStage；26.09 由 Open Targets 臨床紀錄彙整 ClinicalTrials.gov／AACT、ChEMBL 適應症、TTD、EMA、PMDA、FDA 等來源，不是 ChEMBL 的 max_phase；retrieve_clinical_stage）≥ Phase 2；最高只到 Phase 1/2（PHASE_1_2）的藥物另列、不計入"
p["unit"] = "以標的–藥物配對判定：標的入選 = 至少有一個最高階段 ≥ Phase 2、且在已查來源未確認核准用於胰臟癌的藥物，答案依標的列出這些藥物；同一標的若另有已核准用於胰臟癌的藥物（例如 EGFR 與 erlotinib），仍列出並標註。"
p["decided_r4"] = R4 + "：改正階段來源名稱、補上入選單位（題目文字不變）"
edits["pdac_phase2_not_approved"] = {"definitions": d}

d = defs("pdac_nsclc_shared_targets")
d["related_targets"] = {
    "decided": R4,
    "rule": "兩個疾病的相關標的都是 Open Targets 26.09 中與該疾病節點（胰臟癌 → PDAC MONDO_0005184；非小細胞肺癌 → MONDO_0005233）有任何關聯的全部標的，不設分數門檻、不取前 N（與 kinase 題相同）；取不全時答案標為 partial 並列出 fetched／total。",
    "answer_form": "題目沒有門檻，不得自行加門檻；答案很大（26.09 約 6,400 個共享標的），所以報告共享數量，並列出每個標的在兩個疾病的分數。",
}
edits["pdac_nsclc_shared_targets"] = {"definitions": d}

d = defs("pdac_score_tractability_filter")
d["association_score"] = {
    "decided": R4,
    "rule": "「關聯分數」= Open Targets 疾病→標的清單的 overall association score（間接分數，來源預設）；門檻 > 0.7 依此判定，答案註明是間接分數。",
    "checked_2026_11_24": "26.09 PDAC 最高的間接分數是 KRAS 0.529（直接分數最高是 POLE 0.487），沒有標的超過 0.7，正確答案是空集合（只代表在已查來源未找到）。",
}
edits["pdac_score_tractability_filter"] = {
    "research_intent": "以明確分數門檻（> 0.7）與已知小分子結合口袋（tractability 的 High／Med-Quality Pocket）篩選 PDAC 標靶。",
    "definitions": d,
}

d = defs("olaparib_targets_indications")
d["approval_rule"] = {
    "decided": R4,
    "approved_indications": "「核准了哪些適應症」= Open Targets 26.09 的核准紀錄（26.03 起彙整 FDA、EMA、PMDA 等多國來源，不只 ChEMBL）；資料庫核准仍需官方確認。26.09 中 olaparib 的胰臟癌核准記在 pancreatic neoplasm，來源只有 EMA。",
    "pdac": "「胰臟癌是其中之一嗎」以產品層級比對官方仿單判定（目前只收美國 FDA 仿單，來自 openFDA 的仿單表 execution/reviewed_labels.py）：olaparib（LYNPARZA）為有條件核准，限 gBRCAm 轉移性胰臟腺癌、一線含鉑化療至少 16 週未惡化後的維持治療。",
}
edits["olaparib_targets_indications"] = {"definitions": d}

# Unscored: stale reasons and wording
NO_EXT = "專案負責人決定暫不擴充 planner 詞彙"
d = defs("pdac_clinical_mechanism_distribution")
m = d["mechanism_category_rule"]
m["chemotherapy_combination"] = "「化療組合」只指全部由細胞毒性藥物組成的療程；化療加標靶藥的組合不算化療組合，組合內每個藥各自依 mechanism_priority_v1 歸類（一藥一類）"
m["majority"] = "「佔多數」= 藥物數最多的類別（相對多數），不要求過半"
m["question_mapping"] = "回答題目的五個選項時：adc 與 other_antibody 併入「抗體類」；immune_mechanism 中的檢查點抑制劑對應「免疫檢查點抑制劑」，CD3 雙特異性抗體（T 細胞銜接器，不是檢查點抑制劑）併入「抗體類」並標註（題目把雙特異性抗體列在抗體類）；cell_therapy 對應「細胞療法」；targeted_small_molecule 對應「標靶小分子」；chemotherapy 對應「化療組合」。六類與五個選項兩種計數都要列出。"
edits["pdac_clinical_mechanism_distribution"] = {
    "not_scored_reason": f"標準答案未補齊：題目需要的臨床試驗→介入措施→機制與劑型→分類→分布→排序鏈（retrieve_clinical_trials、retrieve_interventions、retrieve_mechanisms_and_modalities、classify_mechanism_categories、aggregate_category_distribution、rank_mechanism_categories）在 operation table 沒有路徑角色，小表無法表達，所以沒有 expected_slots；{NO_EXT}。「臨床開發中」與分類規則已在 definitions 定案，但 executor 的分類仍是 mechanism_category_rules_v1。答案表裡的 define_mechanism_denominator、combination_therapy_multi_label_policy 目前也沒有 operation 帶，要隨詞彙一起補上。補上詞彙、寫好小表後恢復計分。",
    "definitions": d,
}
edits["shp2_fak_safety_expression"] = {
    "not_scored_reason": f"標準答案未補齊：答案表要的 expression_by_tissue（依組織）排序，小表還沒有對應的排序欄位；{NO_EXT}。表現量指標已定（HPA 組織特異性分類＋GTEx median TPM，見 definitions），補進小表後恢復計分。",
}
edits["pdac_withdrawn_terminated_drugs"] = {
    "not_scored_reason": f"標準答案未補齊：題目需要的試驗狀態與終止原因→原因分類→依藥物計畫彙整鏈（retrieve_trial_status_and_stop_reasons、classify_termination_reasons、aggregate_failed_programs）在 operation table 沒有路徑角色，小表無法表達，所以沒有 expected_slots；「撤回」指藥物撤市，目前沒有 operation 讀取；答案表裡的 absence_of_results_not_failure 目前也沒有 operation 帶；{NO_EXT}。補上詞彙與 operation、寫好小表後恢復計分。",
}

apply(edits)

# top level
text = PATH.read_text(encoding="utf-8")
text = text.replace('"version": "1.5"', '"version": "1.6"', 1)
text = text.replace('"chembl_version": null', '"chembl_version": "37"', 1)
old_note = "\"Release the set's facts were reviewed against. The Open Targets API does not report its ChEMBL version; take it from the 26.09 release notes. The set stores plan requirements, not retrieved answers.\""
new_note = json.dumps("Release the set's facts were reviewed against; rechecked live on 2026-11-24. The Open Targets API does not report its ChEMBL version; the 26.09 release notes list ChEMBL 37. Since 26.03, Open Targets' clinical records (Drugs and Clinical Candidates, drug.maximumClinicalStage, the clinical datatype) come from its clinical-reports pipeline (ClinicalTrials.gov via AACT, ChEMBL curated indications, TTD, EMA, PMDA, FDA), not from ChEMBL alone. The set stores plan requirements, not retrieved answers.", ensure_ascii=False)
assert old_note in text
text = text.replace(old_note, new_note, 1)
PATH.write_text(text, encoding="utf-8")
print("applied", sorted(edits))
