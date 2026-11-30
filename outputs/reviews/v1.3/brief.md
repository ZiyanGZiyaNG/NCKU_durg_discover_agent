# Briefing: correctness review of tests/fixtures/planner_acceptance_cases.json (set v1.2)


## A. Operation catalog (the only vocabulary a plan or a label can use)

Format: name | kind | description | contract | path role (what a small-table label can express) | default sources | equivalent names accepted by the answer sheet

- **aggregate_category_distribution** | analysis | 輸入已分類紀錄，計算各類別數量或比例；不用來建立證據層級。 | contract={"requires_aggregation": true, "reserved_outputs": ["category_distribution"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **aggregate_failed_programs** | analysis | 依藥物計畫與終止原因彙整失敗紀錄；缺少結果不等於失敗。 | contract={} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **calculate_coverage_rates** | analysis | 使用已定義的分子與分母計算覆蓋率，不自行改變分母。 | contract={"requires_all": ["coverage_definition"], "provides": ["coverage_rates"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **check_indication** | analysis | 對比已取得的核准適應症與 entity_refs 指定的疾病;在已查來源找不到只能標為『未確認』，不得視為『未核准』。 | contract={"requires_all": ["approval_evidence"], "provides": ["indication_check"], "required_safeguards": ["approval_requires_explicit_source", "database_approval_requires_official_confirmation", "formulation_specific_approval", "missing_not_negative"]} | role={"kind": "check", "subject_type": "disease", "name": "approved_indication", "meaning": "指名的疾病是否在藥物的核准適應症中"} | sources=[] | equivalents=[]
- **classify_kinase_targets** | analysis | 將已解析標的依家族註記判定為 kinase 或非 kinase。 | contract={"requires_any": ["target_candidates", "resolved_target"], "provides": ["target_family_classification", "target_candidates"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **classify_mechanism_categories** | analysis | 依預先定義規則將藥物機制或 modality 分類，組合療法須遵守多標籤政策。 | contract={} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **classify_termination_reasons** | analysis | 將明確的試驗或計畫終止原因分類為安全性、療效或其他。 | contract={} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **compare_association_evidence** | analysis | 以相同維度並列比較多個 disease-target 關聯證據，不建立未定義的綜合分數。 | contract={"requires_all": ["disease_target_association"], "provides": ["association_comparison"], "required_safeguards": ["score_not_comparable_without_context"]} | role={"kind": "follow_up", "subject_type": "target", "name": "default", "aggregation_key": "report_scores_per_disease", "meaning": "並列各疾病的關聯分數，不合成單一分數"} | sources=[] | equivalents=[]
- **compare_disease_rank** | analysis | 檢查 entity_refs 指定的疾病在已排序疾病中的相對位置，不重新查詢疾病清單；不在已取得範圍只能標為『未在已取得清單』，不得視為無關聯。 | contract={"requires_all": ["disease_ranking"], "provides": ["disease_rank_comparison"]} | role={"kind": "check", "subject_type": "disease", "name": "rank_position", "aggregation_key": "disease_relative_rank", "meaning": "指名的疾病在排序結果中的位置（例如是否最強）"} | sources=[] | equivalents=['compare_pdac_rank']
- **compare_disease_rates** | analysis | 比較各疾病已計算的比率，必須使用一致分母定義。 | contract={"requires_all": ["coverage_rates"], "provides": ["disease_rate_comparison"], "required_safeguards": ["same_comparison_denominator"]} | role={"kind": "analysis", "subject_type": "target", "name": "compare_kinase_drug_coverage", "aggregation_key": "compare_disease_rates", "meaning": "幾個疾病的相關標的中，kinase 家族被藥物覆蓋的比例並列比較"} | sources=[] | equivalents=[]
- **compare_evidence_types** | analysis | 比較不同證據類型的分布或貢獻，不把紀錄數直接當 datasource score。 | contract={"requires_any": ["datasource_evidence", "evidence_by_type"], "provides": ["evidence_type_comparison"], "required_safeguards": ["datasource_score_not_record_count"]} | role={"kind": "analysis", "subject_type": "association", "name": "compare_evidence_types", "default_metric": "datasource_contribution", "aggregation_key": "group_by_evidence_type", "meaning": "一條關聯主要來自哪一類證據（依證據類型的貢獻排序）"} | sources=[] | equivalents=[]
- **compare_targets** | analysis | 依一致比較維度並列多個標的的證據，不把缺失值視為零。 | contract={"requires_all": ["normalized_comparison"], "provides": ["target_comparison"]} | role={"kind": "analysis", "subject_type": "association", "name": "compare_targets", "aggregation_key": "group_by_target_and_evidence_type", "meaning": "在相同證據類型維度上並列比較幾個標的與同一疾病的關聯"} | sources=[] | equivalents=[]
- **define_coverage_denominators** | analysis | 在計算覆蓋率前明確定義符合資格的總體、分子與分母。 | contract={"requires_all": ["target_family_classification", "target_drug_evidence"], "provides": ["coverage_definition"], "required_safeguards": ["define_drug_coverage", "same_comparison_denominator"]} | role={"kind": "follow_up", "subject_type": "target", "name": "coverage_denominators", "aggregation_key": "coverage_numerator_denominator", "meaning": "覆蓋率的分子與分母：家族內的相關標的，以及其中有藥物紀錄者"} | sources=[] | equivalents=[]
- **discover_targets** | retrieval | 輸入已解析疾病，取得 disease-associated targets；僅表示疾病關聯，不等同治療有效或可成藥。 | contract={"requires_all": ["resolved_disease"], "provides": ["disease_target_association", "target_candidates"], "supported_filters": ["association_scope"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "disease", "object_type": "target", "name": "associated", "default": true, "meaning": "與疾病相關聯的標的"} | sources=['open_targets'] | equivalents=['discover_targets_per_disease', 'retrieve_disease_targets', 'search_associated_targets', 'target_retrieval']
- **discover_targets_per_disease** | retrieval | 對多個已解析疾病分別取得 associated targets，保留各疾病獨立結果。 | contract={"requires_all": ["resolved_disease"], "provides": ["disease_target_association", "target_candidates"], "supported_filters": ["association_scope"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "disease", "object_type": "target", "per_entity": true, "name": "associated", "meaning": "每個疾病各自的相關聯標的，分開保留"} | sources=['open_targets'] | equivalents=[]
- **filter_first_in_class_candidates** | analysis | 依強證據與來源限定的無已知藥物條件篩選候選，不宣稱絕對不存在藥物。 | contract={"requires_all": ["genetic_somatic_evidence", "target_drug_evidence"], "provides": ["first_in_class_candidates"], "supported_filters": ["max_genetic_somatic_score"], "required_safeguards": ["missing_not_negative", "no_drug_claim_source_bounded_and_dated"]} | role={"kind": "follow_up", "subject_type": "target", "name": "first_in_class_candidates", "aggregation_key": "target_evidence_drug_tractability_join", "needs_stated_filter": "max_genetic_somatic_score", "meaning": "有遺傳或體細胞突變證據、但在已查來源沒有任何藥物的標的"} | sources=[] | equivalents=[]
- **filter_phase2_not_approved_for_disease** | analysis | 保留 Phase 2+ 且未在已查來源確認指定疾病核准的藥物或標的。 | contract={"requires_all": ["clinical_stage_evidence", "approval_evidence"], "required_safeguards": ["approval_requires_explicit_source", "database_approval_requires_official_confirmation", "formulation_specific_approval", "trial_phase_not_approval"]} | role={"kind": "analysis", "subject_type": "target", "name": "phase2_not_approved_for_disease", "aggregation_key": "target_drug_trial_indication_join", "meaning": "已有 Phase 2 以上藥物、但這些藥物在已查來源尚未核准用於起點疾病的標的"} | sources=[] | equivalents=['filter_phase2_not_pdac_approved']
- **filter_supported_without_clinical_drug** | analysis | 保留有指定證據且在已查來源與日期未發現臨床藥物的標的。 | contract={"requires_all": ["genetic_evidence", "clinical_stage_evidence"], "provides": ["supported_without_clinical_drug"], "required_safeguards": ["no_drug_claim_source_bounded_and_dated"]} | role={"kind": "analysis", "subject_type": "target", "name": "supported_without_clinical_drug", "aggregation_key": "target_evidence_drug_join", "meaning": "有 genetic evidence、但在已查來源沒有藥物進入臨床的標的"} | sources=[] | equivalents=[]
- **filter_targets** | analysis | 依 Plan 明列的可執行條件篩選標的；不得以含糊的『足夠證據』代替門檻。 | contract={"requires_any": ["target_candidates", "stratified_target_evidence"], "supported_filters": ["overall_association_score", "rank", "known_drug_count", "exact_disease_drug_count", "tractable_bucket_count", "tractable_modalities", "small_molecule_pocket"]} | role={"kind": "filter", "subject_type": "target", "name": "default"} | sources=[] | equivalents=[]
- **integrate_safety_and_expression** | analysis | 並列整合安全性、終止與正常組織表現，保持事實與風險推論分離。 | contract={"requires_any": ["safety_evidence", "trial_termination_evidence", "normal_tissue_expression"], "provides": ["safety_expression_integration"], "required_safeguards": ["separate_fact_interpretation"]} | role={"kind": "analysis", "subject_type": "target", "name": "integrate_safety_and_expression", "aggregation_key": "group_by_target_risk_and_tissue", "meaning": "把標的的安全性風險、終止試驗與正常組織表現並列整合（事實與推論分開）"} | sources=[] | equivalents=[]
- **intersect_targets** | analysis | 計算各疾病 target 集合交集，保留每個 target 在各疾病的原始證據。 | contract={"requires_all": ["disease_target_association"], "provides": ["target_intersection"]} | role={"kind": "combine", "subject_type": "target", "path_types": ["disease", "target"], "per_entity": true, "then": ["compare_association_evidence"], "name": "intersect", "aggregation_key": "target_set_intersection", "meaning": "幾個疾病都有的相關聯標的（交集），各疾病的分數分開保留"} | sources=[] | equivalents=[]
- **join_cross_indication_paths** | analysis | 連接 disease-drug-target-other disease 路徑，不把關聯誤稱核准適應症。 | contract={"requires_all": ["disease_drug_evidence", "target_drug_evidence", "target_cancer_evidence"], "provides": ["cross_indication_paths"], "required_safeguards": ["association_does_not_imply_indication"]} | role={"kind": "combine", "subject_type": "disease", "path_types": ["disease", "drug", "target", "disease"], "name": "join_path", "aggregation_key": "group_by_drug_and_target", "meaning": "把起點疾病的藥物、藥物的標的、標的的其他疾病串成路徑，保留每條邊"} | sources=[] | equivalents=[]
- **join_disease_target_drug** | analysis | 連接 disease-target 與 target-drug 邊並保留來源；不推論藥物對疾病有效。 | contract={"requires_all": ["disease_target_association", "target_drug_evidence"], "provides": ["disease_target_drug_edges"], "supported_filters": ["existing_drug"], "required_safeguards": ["association_does_not_imply_efficacy"]} | role={"kind": "combine", "subject_type": "drug", "path_types": ["disease", "target", "drug"], "name": "join_path", "fixed_filters": {"existing_drug": true}, "aggregation_key": "disease_target_drug_join", "meaning": "把每個藥物經由它的標的連回起點疾病，保留每條邊與關聯分數"} | sources=[] | equivalents=[]
- **normalize_comparison_dimensions** | analysis | 在比較前統一證據類別、缺失值與分母定義。 | contract={"requires_any": ["evidence_by_type", "datasource_evidence"], "provides": ["normalized_comparison"], "required_safeguards": ["same_comparison_denominator"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **rank_candidates** | analysis | 以明列的主要與次要指標排序候選，ranking 必須使用固定 schema。 | contract={"requires_any": ["disease_target_drug_edges", "stratified_target_evidence", "target_candidates"]} | role={"kind": "rank", "subject_type": "drug", "name": "default", "default_metric": "overall_association_score"} | sources=[] | equivalents=[]
- **rank_datasource_contributions** | analysis | 依 datasource score 或明定貢獻指標排序來源，不依紀錄數替代。 | contract={"requires_all": ["datasource_scores"]} | role={"kind": "analysis", "subject_type": "association", "name": "rank_datasource_contributions", "default_metric": "datasource_score", "aggregation_key": "datasource_contribution_comparison", "meaning": "一條關聯中哪個資料來源貢獻最大（依 datasource score 排序）"} | sources=[] | equivalents=[]
- **rank_diseases** | analysis | 依明列的 disease-target 關聯指標排序疾病。 | contract={"requires_all": ["disease_target_association"], "provides": ["disease_ranking"]} | role={"kind": "rank", "subject_type": "disease", "name": "default", "default_metric": "overall_association_score"} | sources=[] | equivalents=[]
- **rank_mechanism_categories** | analysis | 在完成分類與計數後依 category_count 排序機制類別。 | contract={} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **rank_opportunities** | analysis | 依證據強度與明列警訊排序開發機會，不把排名解釋為成功機率。 | contract={"requires_all": ["first_in_class_candidates", "tractability_evidence"], "provides": ["opportunity_ranking"]} | role={"kind": "analysis", "subject_type": "target", "name": "first_in_class_opportunities", "default_metric": "max_genetic_somatic_score", "meaning": "first-in-class 機會：上述標的依證據強度排序，並附 tractability 偏低警訊"} | sources=[] | equivalents=[]
- **rank_targets** | analysis | 對已取得的標的使用固定 ranking schema 排序；不負責擷取或分層證據。 | contract={"requires_any": ["target_candidates", "stratified_target_evidence"]} | role={"kind": "rank", "subject_type": "target", "name": "default", "default_metric": "overall_association_score"} | sources=[] | equivalents=['prioritize_targets', 'order_targets']
- **resolve_disease** | resolution | 將一個疾病 mention 解析為候選標準實體；Plan 階段不得自行宣稱 ID 已驗證。 | contract={"provides": ["resolved_disease"]} | role={"kind": "resolve", "subject_type": "disease", "name": "default"} | sources=['open_targets'] | equivalents=['entity_resolution', 'normalize_disease']
- **resolve_disease_and_drugs** | resolution | 分別解析一個疾病與多個藥物 mention，保留歧義。 | contract={"provides": ["resolved_disease", "resolved_drug"]} | role={"kind": "resolve", "subject_type": "disease", "name": "with_drugs"} | sources=['open_targets'] | equivalents=[]
- **resolve_disease_target** | resolution | 分別解析一個疾病與一個標的，供 exact-pair 查詢使用。 | contract={"provides": ["resolved_disease", "resolved_target"]} | role={"kind": "resolve", "subject_type": "disease", "name": "pair"} | sources=['open_targets'] | equivalents=[]
- **resolve_disease_targets** | resolution | 分別解析一個疾病與多個標的，供多個 exact-pair 查詢使用。 | contract={"provides": ["resolved_disease", "resolved_target"]} | role={"kind": "resolve", "subject_type": "disease", "name": "pairs"} | sources=['open_targets'] | equivalents=[]
- **resolve_diseases** | resolution | 分別解析多個疾病 mention，不合併不同疾病範圍。 | contract={"provides": ["resolved_disease"]} | role={"kind": "resolve", "subject_type": "disease", "name": "many"} | sources=['open_targets'] | equivalents=[]
- **resolve_drug** | resolution | 將藥物 mention 解析為候選標準實體，保留鹽型、品牌或成分歧義。 | contract={"provides": ["resolved_drug"]} | role={"kind": "resolve", "subject_type": "drug", "name": "default"} | sources=['open_targets'] | equivalents=['normalize_drug']
- **resolve_target** | resolution | 將基因或標的 mention 解析為候選標準實體，保留同義詞歧義。 | contract={"provides": ["resolved_target"]} | role={"kind": "resolve", "subject_type": "target", "name": "default"} | sources=['open_targets'] | equivalents=['normalize_target']
- **resolve_target_variants** | resolution | 解析 target 與特定變異型，變異證據不得回退為未分型 target 證據。 | contract={"provides": ["resolved_target", "resolved_target_variants"], "required_safeguards": ["variant_specificity_required"]} | role={"kind": "resolve", "subject_type": "target", "name": "variant", "scope_filter": "target_variant", "scope_grouping": "group_by_variant"} | sources=['open_targets'] | equivalents=[]
- **resolve_targets** | resolution | 分別解析多個 target mention，不合併不同蛋白或基因。 | contract={"provides": ["resolved_target"]} | role={"kind": "resolve", "subject_type": "target", "name": "many"} | sources=['open_targets'] | equivalents=[]
- **retrieve_approved_indications** | retrieval | 取得資料庫記錄的核准適應症；正式核准結論仍需官方來源確認。 | contract={"requires_any": ["resolved_drug", "target_drug_evidence"], "provides": ["approval_evidence"], "supported_filters": ["approval_status"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "drug", "object_type": "disease", "name": "approved_indication", "default": true, "fixed_filters": {"approval_status": "approved"}, "meaning": "藥物的核准適應症"} | sources=['open_targets', 'chembl'] | equivalents=[]
- **retrieve_associated_diseases** | retrieval | 輸入已解析 target，取得 target-associated diseases 與關聯證據。 | contract={"requires_all": ["resolved_target"], "provides": ["disease_target_association"], "supported_filters": ["association_scope"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "target", "object_type": "disease", "name": "associated", "default": true, "meaning": "與標的相關聯的疾病"} | sources=['open_targets'] | equivalents=[]
- **retrieve_clinical_stage** | retrieval | 取得 target-drug 或 drug program 的臨床開發階段；phase 不等於核准。 | contract={"requires_all": ["target_drug_evidence"], "provides": ["clinical_stage_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_clinical_trials** | retrieval | 依疾病、藥物或標的條件取得臨床試驗與狀態、日期及來源。 | contract={"provides": ["clinical_trial_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_datasource_evidence** | retrieval | 取得 exact pair 的 datasource-level 原始證據與證據類型。 | contract={"requires_all": ["disease_target_association"], "provides": ["datasource_evidence"], "supported_filters": ["evidence_type"], "required_safeguards": ["datasource_score_not_record_count", "missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=['open_targets'] | equivalents=[]
- **retrieve_datasource_scores** | retrieval | 取得 exact pair 的 datasource-level scores；score 不等於紀錄數或機率。 | contract={"requires_all": ["disease_target_association"], "provides": ["datasource_scores"], "required_safeguards": ["datasource_score_not_record_count", "missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_disease_drugs** | retrieval | 取得與疾病用途相關的藥物紀錄，並區分核准、試驗與關聯。 | contract={"requires_all": ["resolved_disease"], "provides": ["disease_drug_evidence"], "supported_filters": ["approved_for_index_disease"], "required_safeguards": ["approval_requires_explicit_source", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "disease", "object_type": "drug", "name": "known_drug", "default": true, "meaning": "用於該疾病的藥物"} | sources=['open_targets', 'chembl'] | equivalents=[]
- **retrieve_drug_targets** | retrieval | 輸入已解析藥物，取得其已知作用標的與 mechanism evidence。 | contract={"requires_all": ["resolved_drug"], "provides": ["target_drug_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "drug", "object_type": "target", "name": "mechanism_target", "default": true, "meaning": "藥物的作用標的"} | sources=['open_targets', 'chembl'] | equivalents=[]
- **retrieve_evidence_by_type** | retrieval | 依指定 evidence type 取得可比較的證據並保留 datasource。 | contract={"requires_all": ["disease_target_association"], "provides": ["evidence_by_type"], "supported_filters": ["evidence_type"], "required_safeguards": ["datasource_score_not_record_count", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "attribute", "subject_type": "association", "name": "evidence_by_type", "fixed_filters": {"evidence_type": {"in": ["genetic_association", "somatic_mutation", "known_drug", "affected_pathway", "rna_expression", "literature", "animal_model"]}}, "meaning": "關聯依證據類型分開的分數"} | sources=['open_targets'] | equivalents=[]
- **retrieve_exact_pair** | retrieval | 以已解析 disease ID 與 target ID 直接查詢單一關聯，不用排名窗口代替。 | contract={"requires_all": ["resolved_disease", "resolved_target"], "provides": ["disease_target_association"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "target", "object_type": "disease", "name": "exact", "meaning": "指名標的與指名疾病之間的那一條關聯"} | sources=['open_targets'] | equivalents=['retrieve_disease_target_pair', 'query_exact_association']
- **retrieve_exact_pairs** | retrieval | 對多個已解析 disease-target 配對分別執行 exact-pair 查詢。 | contract={"requires_all": ["resolved_disease", "resolved_target"], "provides": ["disease_target_association"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "target", "object_type": "disease", "per_entity": true, "name": "exact", "meaning": "幾個指名標的各自與指名疾病之間的關聯，分開保留"} | sources=['open_targets'] | equivalents=['retrieve_disease_target_pairs', 'query_exact_associations']
- **retrieve_genetic_and_somatic_evidence** | retrieval | 取得遺傳與體細胞突變證據並保持兩類可區分。 | contract={"requires_any": ["target_candidates", "disease_target_association"], "provides": ["genetic_somatic_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=['open_targets'] | equivalents=[]
- **retrieve_genetic_evidence** | retrieval | 取得 disease-target genetic evidence；不包含未指定的其他證據類型。 | contract={"requires_any": ["target_candidates", "disease_target_association"], "provides": ["genetic_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=['open_targets'] | equivalents=[]
- **retrieve_interventions** | retrieval | 從已取得臨床試驗抽取介入措施、組合與角色。 | contract={"required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_mechanisms** | retrieval | 取得藥物-target 作用機制；不推論疾病療效或核准。 | contract={"required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "attribute", "subject_type": "drug", "name": "mechanism_of_action", "meaning": "藥物的作用機制"} | sources=['open_targets', 'chembl'] | equivalents=[]
- **retrieve_mechanisms_and_modalities** | retrieval | 取得介入措施的 mechanism 與 modality，供一致分類使用。 | contract={"required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_negative_publications** | retrieval | 查找明確報告負面、安全性或療效失敗的文獻；無文獻不等於成功。 | contract={"required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_normal_tissue_expression** | retrieval | 取得 target 在正常組織的表現資料；高表現不直接等於毒性。 | contract={"requires_any": ["resolved_target", "target_candidates"], "provides": ["normal_tissue_expression"], "required_safeguards": ["expression_not_toxicity", "missing_not_negative", "provenance_pagination_truncation", "specialized_expression_source_confirmation_required"]} | role={"kind": "attribute", "subject_type": "target", "name": "normal_tissue_expression", "meaning": "標的在正常組織的表現量"} | sources=['open_targets'] | equivalents=[]
- **retrieve_safety_evidence** | retrieval | 取得 target 或藥物的已知安全性證據與來源，不以機制推測代替事實。 | contract={"requires_any": ["resolved_target", "target_candidates"], "provides": ["safety_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "attribute", "subject_type": "target", "then": ["retrieve_trial_terminations"], "name": "safety_risk", "meaning": "標的已知的安全性風險（含已終止試驗及其理由）"} | sources=['open_targets'] | equivalents=[]
- **retrieve_target_cancers** | retrieval | 輸入 target，取得其關聯癌別；關聯不代表治療適應症。 | contract={"requires_any": ["target_drug_evidence", "resolved_target", "target_candidates"], "provides": ["target_cancer_evidence"], "supported_filters": ["cancer_only", "exclude_index_disease"], "required_safeguards": ["association_does_not_imply_indication", "missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "target", "object_type": "disease", "name": "cancer", "meaning": "標的關聯的癌別"} | sources=['open_targets'] | equivalents=[]
- **retrieve_target_drugs** | retrieval | 輸入已解析 target，取得已知 target-drug 關係與證據；不負責 tractability、疾病療效或核准。 | contract={"requires_any": ["resolved_target", "target_candidates"], "provides": ["target_drug_evidence"], "supported_filters": ["target_variant"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role={"kind": "hop", "subject_type": "target", "object_type": "drug", "name": "known_drug", "default": true, "meaning": "作用在標的上的已知藥物"} | sources=['open_targets', 'chembl'] | equivalents=['retrieve_drugs_for_targets', 'search_target_drugs']
- **retrieve_tractability** | retrieval | 輸入已解析 target，取得可成藥性與小分子 tractability 證據；不表示已有藥物或療效。 | contract={"requires_any": ["resolved_target", "target_candidates"], "provides": ["tractability_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation", "tractability_not_efficacy"]} | role={"kind": "attribute", "subject_type": "target", "name": "tractability", "meaning": "標的的可成藥性（tractability）"} | sources=['open_targets'] | equivalents=[]
- **retrieve_trial_status_and_stop_reasons** | retrieval | 取得試驗狀態及明確停止原因，缺少結果不得推定失敗。 | contract={"required_safeguards": ["missing_not_negative", "provenance_pagination_truncation"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]
- **retrieve_trial_terminations** | retrieval | 取得已終止試驗及原始終止理由，不自行推測原因。 | contract={"requires_any": ["resolved_target", "target_candidates"], "provides": ["trial_termination_evidence"], "required_safeguards": ["missing_not_negative", "provenance_pagination_truncation", "termination_reason_required"]} | role=NONE (cannot appear in a small-table label) | sources=['open_targets'] | equivalents=[]
- **stratify_target_evidence_layers** | analysis | 輸入疾病關聯、target-drug 與 tractability 證據，分層輸出疾病相關標的及具轉譯支持標的；不做類別計數。 | contract={"requires_all": ["disease_target_association", "target_drug_evidence", "tractability_evidence"], "provides": ["stratified_target_evidence"], "requires_aggregation": true, "reserved_outputs": ["target_translation_layer"]} | role=NONE (cannot appear in a small-table label) | sources=[] | equivalents=[]

## B. Filters, rankings and slot vocabulary

FILTER_MEANINGS (filters a question can state in the small table): {
 "cancer_only": "只保留癌症類疾病",
 "exclude_index_disease": "排除起點疾病本身（「其他」疾病）",
 "evidence_type": "只看題目點名的證據類型；value 是清單",
 "overall_association_score": "與疾病的關聯分數門檻；value 例如 {\"gt\": 0.7}，數字要寫在題目裡",
 "small_molecule_pocket": "具已知小分子結合口袋（Open Targets tractability 的 High／Med-Quality Pocket；不含已核准藥、臨床藥、配體等其他小分子類別）",
 "max_genetic_somatic_score": "遺傳或體細胞突變證據分數的門檻；value 例如 {\"gte\": 0.5}，數字要寫在題目裡",
 "approved_for_index_disease": "只保留在已查來源核准用於起點疾病的藥物（題目寫「已核准用於」時才用；資料庫核准仍需官方確認）"
}

FILTER_RULES (filters that become a filter step): {"overall_association_score": {"field": "overall_association_score", "requires": "disease_target_association"}, "small_molecule_pocket": {"field": "small_molecule_pocket", "condition": {"eq": true}, "requires": "tractability_evidence"}}

FILTER_VALUES: {"evidence_type": ["genetic_association", "somatic_mutation", "known_drug", "affected_pathway", "rna_expression", "literature", "animal_model"]}

FILTER_SAFEGUARDS: {"approved_for_index_disease": ["database_approval_requires_official_confirmation", "formulation_specific_approval"]}

RANKING_KEY_EQUIVALENCES (metric names the answer sheet treats as the same): {"overall_association_score": ["association_score", "overall_association_score", "target_association_score"]}

ANALYSIS names (slots.analyses[].name -> operation): {"compare_kinase_drug_coverage": "compare_disease_rates", "compare_evidence_types": "compare_evidence_types", "compare_targets": "compare_targets", "phase2_not_approved_for_disease": "filter_phase2_not_approved_for_disease", "supported_without_clinical_drug": "filter_supported_without_clinical_drug", "integrate_safety_and_expression": "integrate_safety_and_expression", "rank_datasource_contributions": "rank_datasource_contributions", "first_in_class_opportunities": "rank_opportunities"}

CHECK kinds: {"('disease', 'approved_indication')": "check_indication", "('disease', 'rank_position')": "compare_disease_rank"}

EVIDENCE attributes: {"('association', 'evidence_by_type')": "retrieve_evidence_by_type", "('drug', 'mechanism_of_action')": "retrieve_mechanisms", "('target', 'normal_tissue_expression')": "retrieve_normal_tissue_expression", "('target', 'safety_risk')": "retrieve_safety_evidence", "('target', 'tractability')": "retrieve_tractability"}

HOPS: {"('disease', 'target', 'associated')": "discover_targets", "('drug', 'disease', 'approved_indication')": "retrieve_approved_indications", "('target', 'disease', 'associated')": "retrieve_associated_diseases", "('disease', 'drug', 'known_drug')": "retrieve_disease_drugs", "('drug', 'target', 'mechanism_target')": "retrieve_drug_targets", "('target', 'disease', 'exact')": "retrieve_exact_pair", "('target', 'disease', 'cancer')": "retrieve_target_cancers", "('target', 'drug', 'known_drug')": "retrieve_target_drugs"}

COMBINE: {"('intersect', ('disease', 'target'))": "intersect_targets", "('join_path', ('disease', 'drug', 'target', 'disease'))": "join_cross_indication_paths", "('join_path', ('disease', 'target', 'drug'))": "join_disease_target_drug"}

RANK: {"('drug', 'default')": "rank_candidates", "('disease', 'default')": "rank_diseases", "('target', 'default')": "rank_targets"}

## C. The 9 questions whose two halves disagree (review these)

### cldn182_pdac_evidence_types (development) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "cldn182_pdac_evidence_types",
 "evaluation_set": "development",
 "question": "CLDN18.2 與胰臟癌的關聯，主要來自哪類證據？體細胞突變、表現量資料還是文獻？",
 "research_intent": "分解 CLDN18.2-PDAC 關聯的證據類型與來源貢獻。",
 "required_entities": [
  {
   "entity_type": "target",
   "mention": "CLDN18.2"
  },
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease_target",
  "retrieve_exact_pair",
  "retrieve_datasource_evidence",
  "compare_evidence_types"
 ],
 "required_dependencies": [
  [
   "resolve_disease_target",
   "retrieve_exact_pair"
  ],
  [
   "retrieve_exact_pair",
   "retrieve_datasource_evidence"
  ],
  [
   "retrieve_datasource_evidence",
   "compare_evidence_types"
  ]
 ],
 "required_sources": [
  "open_targets",
  "europe_pmc"
 ],
 "required_safeguards": [
  "datasource_score_not_record_count",
  "missing_not_negative",
  "provenance_pagination_truncation",
  "isoform_resolved_to_gene_level"
 ],
 "required_filters": [
  "evidence_type"
 ],
 "required_ranking": [
  "datasource_contribution"
 ],
 "required_aggregation": [
  "group_by_evidence_type"
 ],
 "allowed_characteristics": [
  "evidence_directed",
  "comparison_and_aggregation"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "CLDN18.2",
    "type": "target"
   },
   {
    "mention": "胰臟癌",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "CLDN18.2",
    "types": [
     "target",
     "disease"
    ],
    "end": "胰臟癌"
   }
  ],
  "filters": [
   {
    "name": "evidence_type",
    "on_type": "association",
    "value": [
     "somatic_mutation",
     "rna_expression",
     "literature"
    ]
   }
  ],
  "analyses": [
   {
    "name": "compare_evidence_types"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_sources": [
   "europe_pmc"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_disease_target_1",
   "op": "resolve_disease_target",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_exact_pair_2",
   "op": "retrieve_exact_pair",
   "depends_on": [
    "resolve_disease_target_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_datasource_evidence_3",
   "op": "retrieve_datasource_evidence",
   "depends_on": [
    "retrieve_exact_pair_2"
   ],
   "filters": {
    "evidence_type": {
     "in": [
      "somatic_mutation",
      "rna_expression",
      "literature"
     ]
    }
   },
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "compare_evidence_types_4",
   "op": "compare_evidence_types",
   "depends_on": [
    "retrieve_datasource_evidence_3"
   ],
   "filters": {},
   "sources": [],
   "ranking": {
    "primary_metric": "datasource_contribution",
    "direction": "descending",
    "secondary_metrics": []
   },
   "aggregation_keys": [
    "group_by_evidence_type"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### pdac_genetic_supported_without_clinical_drug (development) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "pdac_genetic_supported_without_clinical_drug",
 "evaluation_set": "development",
 "question": "胰臟癌有沒有 genetic evidence 支持、但還沒有藥物進入臨床的標的？",
 "research_intent": "找出有遺傳證據且沒有已確認臨床藥物的 PDAC 標靶，區分沒有與未知。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease",
  "discover_targets",
  "retrieve_genetic_evidence",
  "retrieve_target_drugs",
  "retrieve_clinical_stage",
  "filter_supported_without_clinical_drug"
 ],
 "required_dependencies": [
  [
   "resolve_disease",
   "discover_targets"
  ],
  [
   "discover_targets",
   "retrieve_genetic_evidence"
  ],
  [
   "discover_targets",
   "retrieve_target_drugs"
  ],
  [
   "retrieve_target_drugs",
   "retrieve_clinical_stage"
  ],
  [
   "retrieve_genetic_evidence",
   "filter_supported_without_clinical_drug"
  ],
  [
   "retrieve_clinical_stage",
   "filter_supported_without_clinical_drug"
  ]
 ],
 "required_sources": [
  "open_targets",
  "clinicaltrials_gov",
  "chembl"
 ],
 "required_safeguards": [
  "missing_not_negative",
  "no_drug_claim_source_bounded_and_dated",
  "association_score_not_probability",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "genetic_evidence",
  "clinical_stage"
 ],
 "required_ranking": [],
 "required_aggregation": [
  "target_evidence_drug_join"
 ],
 "allowed_characteristics": [
  "filter_and_rank",
  "multi_hop",
  "safety_and_negative_knowledge"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "胰臟癌",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "胰臟癌",
    "types": [
     "disease",
     "target"
    ]
   }
  ],
  "analyses": [
   {
    "name": "supported_without_clinical_drug"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_sources": [
   "clinicaltrials_gov"
  ],
  "missing_filters": [
   "clinical_stage",
   "genetic_evidence"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_disease_1",
   "op": "resolve_disease",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "discover_targets_2",
   "op": "discover_targets",
   "depends_on": [
    "resolve_disease_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_genetic_evidence_3",
   "op": "retrieve_genetic_evidence",
   "depends_on": [
    "discover_targets_2"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_target_drugs_4",
   "op": "retrieve_target_drugs",
   "depends_on": [
    "discover_targets_2"
   ],
   "filters": {},
   "sources": [
    "open_targets",
    "chembl"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_clinical_stage_5",
   "op": "retrieve_clinical_stage",
   "depends_on": [
    "retrieve_target_drugs_4"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "filter_supported_without_clinical_drug_6",
   "op": "filter_supported_without_clinical_drug",
   "depends_on": [
    "retrieve_genetic_evidence_3",
    "retrieve_clinical_stage_5"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "target_evidence_drug_join"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### pdac_phase2_not_approved (internal_holdout) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "pdac_phase2_not_approved",
 "evaluation_set": "internal_holdout",
 "question": "哪些胰臟癌相關標的已有 Phase 2 以上的臨床藥物，但這些藥物尚未核准用於胰臟癌？",
 "research_intent": "找出具 Phase 2+ 藥物但未確認 PDAC 核准適應症的標靶。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease",
  "discover_targets",
  "retrieve_target_drugs",
  "retrieve_clinical_trials",
  "retrieve_approved_indications",
  "filter_phase2_not_approved_for_disease"
 ],
 "required_dependencies": [
  [
   "resolve_disease",
   "discover_targets"
  ],
  [
   "discover_targets",
   "retrieve_target_drugs"
  ],
  [
   "retrieve_target_drugs",
   "retrieve_clinical_trials"
  ],
  [
   "retrieve_target_drugs",
   "retrieve_approved_indications"
  ],
  [
   "retrieve_clinical_trials",
   "filter_phase2_not_approved_for_disease"
  ],
  [
   "retrieve_approved_indications",
   "filter_phase2_not_approved_for_disease"
  ]
 ],
 "required_sources": [
  "open_targets",
  "clinicaltrials_gov",
  "chembl"
 ],
 "required_safeguards": [
  "approval_requires_explicit_source",
  "trial_phase_not_approval",
  "missing_not_negative",
  "provenance_pagination_truncation",
  "database_approval_requires_official_confirmation",
  "formulation_specific_approval"
 ],
 "required_filters": [
  "minimum_phase",
  "exclude_pdac_approval"
 ],
 "required_ranking": [],
 "required_aggregation": [
  "target_drug_trial_indication_join"
 ],
 "allowed_characteristics": [
  "filter_and_rank",
  "multi_hop"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "胰臟癌",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "胰臟癌",
    "types": [
     "disease",
     "target",
     "drug"
    ]
   }
  ],
  "analyses": [
   {
    "name": "phase2_not_approved_for_disease"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_capabilities": [
   "retrieve_clinical_trials"
  ],
  "missing_dependencies": [
   "retrieve_target_drugs->retrieve_clinical_trials",
   "retrieve_clinical_trials->filter_phase2_not_approved_for_disease"
  ],
  "missing_sources": [
   "clinicaltrials_gov"
  ],
  "missing_filters": [
   "exclude_pdac_approval",
   "minimum_phase"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_disease_1",
   "op": "resolve_disease",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "discover_targets_2",
   "op": "discover_targets",
   "depends_on": [
    "resolve_disease_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_target_drugs_3",
   "op": "retrieve_target_drugs",
   "depends_on": [
    "discover_targets_2"
   ],
   "filters": {},
   "sources": [
    "open_targets",
    "chembl"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_clinical_stage_4",
   "op": "retrieve_clinical_stage",
   "depends_on": [
    "retrieve_target_drugs_3"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_approved_indications_5",
   "op": "retrieve_approved_indications",
   "depends_on": [
    "retrieve_target_drugs_3"
   ],
   "filters": {
    "approval_status": "approved"
   },
   "sources": [
    "open_targets",
    "chembl"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "filter_phase2_not_approved_for_disease_6",
   "op": "filter_phase2_not_approved_for_disease",
   "depends_on": [
    "retrieve_clinical_stage_4",
    "retrieve_approved_indications_5"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "target_drug_trial_indication_join"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### pdac_first_in_class_opportunity (development) — LABEL_DOES_NOT_ASSEMBLE

Case JSON:
```json
{
 "case_id": "pdac_first_in_class_opportunity",
 "evaluation_set": "development",
 "question": "幫我找 first-in-class 的機會：與 PDAC 有強遺傳／體細胞突變證據、但目前沒有任何藥物作用在上面的標的。",
 "research_intent": "尋找強遺傳或體細胞證據、缺乏已知藥物並同步回報 tractability 的標靶。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "PDAC"
  }
 ],
 "required_operations": [
  "resolve_disease",
  "discover_targets",
  "retrieve_genetic_and_somatic_evidence",
  "retrieve_target_drugs",
  "retrieve_tractability",
  "filter_first_in_class_candidates",
  "rank_opportunities"
 ],
 "required_dependencies": [
  [
   "resolve_disease",
   "discover_targets"
  ],
  [
   "discover_targets",
   "retrieve_genetic_and_somatic_evidence"
  ],
  [
   "discover_targets",
   "retrieve_target_drugs"
  ],
  [
   "discover_targets",
   "retrieve_tractability"
  ],
  [
   "retrieve_genetic_and_somatic_evidence",
   "filter_first_in_class_candidates"
  ],
  [
   "retrieve_target_drugs",
   "filter_first_in_class_candidates"
  ],
  [
   "retrieve_tractability",
   "rank_opportunities"
  ],
  [
   "filter_first_in_class_candidates",
   "rank_opportunities"
  ]
 ],
 "required_sources": [
  "open_targets",
  "chembl"
 ],
 "required_safeguards": [
  "no_drug_claim_source_bounded_and_dated",
  "tractability_not_efficacy",
  "missing_not_negative",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "strong_genetic_or_somatic_evidence",
  "no_known_drug"
 ],
 "required_ranking": [],
 "required_aggregation": [
  "target_evidence_drug_tractability_join"
 ],
 "allowed_characteristics": [
  "filter_and_rank",
  "multi_hop",
  "safety_and_negative_knowledge"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "PDAC",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "PDAC",
    "types": [
     "disease",
     "target"
    ]
   }
  ],
  "analyses": [
   {
    "name": "first_in_class_opportunities"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "error": "analyses: filter_first_in_class_candidates needs a stated max_genetic_somatic_score threshold; the question gives none and the project has not defined one"
}
```
### compare_kras_cldn182_pdac (development) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "compare_kras_cldn182_pdac",
 "evaluation_set": "development",
 "question": "比較 KRAS 和 CLDN18.2 在胰臟癌上的證據概況——一個是驅動突變、一個是表面抗原，證據類型分布有何不同？",
 "research_intent": "在同一疾病背景下以一致維度比較兩個標靶的證據類型。",
 "required_entities": [
  {
   "entity_type": "target",
   "mention": "KRAS"
  },
  {
   "entity_type": "target",
   "mention": "CLDN18.2"
  },
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease_targets",
  "retrieve_exact_pairs",
  "retrieve_evidence_by_type",
  "normalize_comparison_dimensions",
  "compare_targets"
 ],
 "required_dependencies": [
  [
   "resolve_disease_targets",
   "retrieve_exact_pairs"
  ],
  [
   "retrieve_exact_pairs",
   "retrieve_evidence_by_type"
  ],
  [
   "retrieve_evidence_by_type",
   "normalize_comparison_dimensions"
  ],
  [
   "normalize_comparison_dimensions",
   "compare_targets"
  ]
 ],
 "required_sources": [
  "open_targets",
  "europe_pmc"
 ],
 "required_safeguards": [
  "same_comparison_denominator",
  "datasource_score_not_record_count",
  "missing_not_negative",
  "provenance_pagination_truncation",
  "isoform_resolved_to_gene_level"
 ],
 "required_filters": [
  "evidence_type"
 ],
 "required_ranking": [],
 "required_aggregation": [
  "group_by_target_and_evidence_type"
 ],
 "allowed_characteristics": [
  "comparison_and_aggregation",
  "evidence_directed"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "KRAS",
    "type": "target"
   },
   {
    "mention": "CLDN18.2",
    "type": "target"
   },
   {
    "mention": "胰臟癌",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "KRAS",
    "types": [
     "target",
     "disease"
    ],
    "end": "胰臟癌"
   },
   {
    "start": "CLDN18.2",
    "types": [
     "target",
     "disease"
    ],
    "end": "胰臟癌"
   }
  ],
  "analyses": [
   {
    "name": "compare_targets"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_sources": [
   "europe_pmc"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_disease_targets_1",
   "op": "resolve_disease_targets",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_exact_pairs_2",
   "op": "retrieve_exact_pairs",
   "depends_on": [
    "resolve_disease_targets_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_evidence_by_type_3",
   "op": "retrieve_evidence_by_type",
   "depends_on": [
    "retrieve_exact_pairs_2"
   ],
   "filters": {
    "evidence_type": {
     "in": [
      "genetic_association",
      "somatic_mutation",
      "known_drug",
      "affected_pathway",
      "rna_expression",
      "literature",
      "animal_model"
     ]
    }
   },
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "normalize_comparison_dimensions_4",
   "op": "normalize_comparison_dimensions",
   "depends_on": [
    "retrieve_evidence_by_type_3"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "compare_targets_5",
   "op": "compare_targets",
   "depends_on": [
    "normalize_comparison_dimensions_4"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "group_by_target_and_evidence_type"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### pdac_clinical_mechanism_distribution (development) — NO_LABEL

Case JSON:
```json
{
 "case_id": "pdac_clinical_mechanism_distribution",
 "evaluation_set": "development",
 "question": "胰臟癌臨床開發中的藥物，哪一種機制類別佔多數？標靶小分子、抗體類（單株抗體、ADC、雙特異性抗體）、細胞療法（CAR-T）、免疫檢查點抑制劑，還是化療組合？",
 "research_intent": "定義一致分類後統計 PDAC 臨床藥物的機制與 modality 分布。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease",
  "retrieve_clinical_trials",
  "retrieve_interventions",
  "retrieve_mechanisms_and_modalities",
  "classify_mechanism_categories",
  "aggregate_category_distribution",
  "rank_mechanism_categories"
 ],
 "required_dependencies": [
  [
   "resolve_disease",
   "retrieve_clinical_trials"
  ],
  [
   "retrieve_clinical_trials",
   "retrieve_interventions"
  ],
  [
   "retrieve_interventions",
   "retrieve_mechanisms_and_modalities"
  ],
  [
   "retrieve_mechanisms_and_modalities",
   "classify_mechanism_categories"
  ],
  [
   "classify_mechanism_categories",
   "aggregate_category_distribution"
  ],
  [
   "aggregate_category_distribution",
   "rank_mechanism_categories"
  ]
 ],
 "required_sources": [
  "clinicaltrials_gov",
  "chembl",
  "open_targets"
 ],
 "required_safeguards": [
  "define_mechanism_denominator",
  "combination_therapy_multi_label_policy",
  "missing_not_negative",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "pdac_trials",
  "clinical_development"
 ],
 "required_ranking": [
  "category_count"
 ],
 "required_aggregation": [
  "mechanism_category_distribution"
 ],
 "allowed_characteristics": [
  "comparison_and_aggregation",
  "multi_hop"
 ],
 "expected_slots": null,
 "definitions": {
  "mechanism_category_rule": {
   "version": "mechanism_priority_v1",
   "decided": "2026-11-23",
   "unit": "drug",
   "one_category_per_drug": true,
   "why": "題目只要一個「佔多數」的答案，所以每個藥只能落在一格",
   "priority": [
    "cell_therapy",
    "immune_mechanism",
    "adc",
    "other_antibody",
    "targeted_small_molecule",
    "chemotherapy"
   ],
   "categories": {
    "cell_therapy": "細胞療法（CAR-T 等）",
    "immune_mechanism": "免疫機轉：免疫檢查點抑制劑、CD3 雙特異性抗體",
    "adc": "抗體藥物複合體（ADC）",
    "other_antibody": "其他抗體（單株抗體、非 CD3 的雙特異性抗體）",
    "targeted_small_molecule": "標靶小分子",
    "chemotherapy": "細胞毒性化療"
   },
   "modality_field": "每個藥另存劑型（small_molecule／antibody／cell），之後做 modality × mechanism 兩軸分析不必重抓資料",
   "chemotherapy_combination": "「化療組合」只指全部由細胞毒性藥物組成的療程；化療加標靶藥的組合不算化療組合，組合內每個藥照多標籤政策各自歸類",
   "executor": "尚未實作：classify_mechanism_categories 仍用 mechanism_category_rules_v1（依 action_type 關鍵字）"
  }
 },
 "scored": true,
 "not_scored_reason": null
}
```
### kinase_drug_coverage_pdac_vs_lung (internal_holdout) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "kinase_drug_coverage_pdac_vs_lung",
 "evaluation_set": "internal_holdout",
 "question": "統計 kinase 家族在胰臟癌相關標的中被藥物覆蓋的比例，並與其在肺癌中的覆蓋率比較。",
 "research_intent": "使用相同分母與藥物覆蓋定義，比較兩疾病的 kinase 標靶覆蓋率。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  },
  {
   "entity_type": "disease",
   "mention": "肺癌"
  },
  {
   "entity_type": "target",
   "mention": "kinase 家族"
  }
 ],
 "required_operations": [
  "resolve_diseases",
  "discover_targets_per_disease",
  "classify_kinase_targets",
  "retrieve_target_drugs",
  "define_coverage_denominators",
  "calculate_coverage_rates",
  "compare_disease_rates"
 ],
 "required_dependencies": [
  [
   "resolve_diseases",
   "discover_targets_per_disease"
  ],
  [
   "discover_targets_per_disease",
   "classify_kinase_targets"
  ],
  [
   "classify_kinase_targets",
   "retrieve_target_drugs"
  ],
  [
   "retrieve_target_drugs",
   "define_coverage_denominators"
  ],
  [
   "define_coverage_denominators",
   "calculate_coverage_rates"
  ],
  [
   "calculate_coverage_rates",
   "compare_disease_rates"
  ]
 ],
 "required_sources": [
  "open_targets",
  "chembl"
 ],
 "required_safeguards": [
  "same_comparison_denominator",
  "define_drug_coverage",
  "missing_not_negative",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "target_family_kinase"
 ],
 "required_ranking": [],
 "required_aggregation": [
  "coverage_numerator_denominator",
  "compare_disease_rates"
 ],
 "allowed_characteristics": [
  "comparison_and_aggregation",
  "multi_hop"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "kinase 家族",
    "type": "target",
    "role": "context"
   },
   {
    "mention": "胰臟癌",
    "type": "disease"
   },
   {
    "mention": "肺癌",
    "type": "disease"
   }
  ],
  "paths": [
   {
    "start": "胰臟癌",
    "types": [
     "disease",
     "target"
    ]
   },
   {
    "start": "肺癌",
    "types": [
     "disease",
     "target"
    ]
   }
  ],
  "analyses": [
   {
    "name": "compare_kinase_drug_coverage"
   }
  ]
 },
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_filters": [
   "target_family_kinase"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_diseases_1",
   "op": "resolve_diseases",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "discover_targets_per_disease_2",
   "op": "discover_targets_per_disease",
   "depends_on": [
    "resolve_diseases_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "classify_kinase_targets_3",
   "op": "classify_kinase_targets",
   "depends_on": [
    "discover_targets_per_disease_2"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_target_drugs_4",
   "op": "retrieve_target_drugs",
   "depends_on": [
    "classify_kinase_targets_3"
   ],
   "filters": {},
   "sources": [
    "open_targets",
    "chembl"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "define_coverage_denominators_5",
   "op": "define_coverage_denominators",
   "depends_on": [
    "classify_kinase_targets_3",
    "retrieve_target_drugs_4"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "coverage_numerator_denominator"
   ]
  },
  {
   "step": "calculate_coverage_rates_6",
   "op": "calculate_coverage_rates",
   "depends_on": [
    "define_coverage_denominators_5"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "compare_disease_rates_7",
   "op": "compare_disease_rates",
   "depends_on": [
    "calculate_coverage_rates_6"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "compare_disease_rates"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### shp2_fak_safety_expression (internal_holdout) — LABEL_PLAN_FAILS_ANSWER_SHEET

Case JSON:
```json
{
 "case_id": "shp2_fak_safety_expression",
 "evaluation_set": "internal_holdout",
 "question": "抑制 SHP2 或 FAK 這類 KRAS pathway 上游／旁路標的，有什麼已知的安全風險？它們在哪些正常組織高表現？",
 "research_intent": "整合 SHP2、FAK 的安全性證據與正常組織表現，保留已知、未知及推論界線。",
 "required_entities": [
  {
   "entity_type": "target",
   "mention": "SHP2"
  },
  {
   "entity_type": "target",
   "mention": "FAK"
  },
  {
   "entity_type": "mechanism",
   "mention": "KRAS pathway"
  },
  {
   "entity_type": "tissue",
   "mention": "正常組織"
  }
 ],
 "required_operations": [
  "resolve_targets",
  "retrieve_safety_evidence",
  "retrieve_trial_terminations",
  "retrieve_normal_tissue_expression",
  "integrate_safety_and_expression"
 ],
 "required_dependencies": [
  [
   "resolve_targets",
   "retrieve_safety_evidence"
  ],
  [
   "resolve_targets",
   "retrieve_trial_terminations"
  ],
  [
   "resolve_targets",
   "retrieve_normal_tissue_expression"
  ],
  [
   "retrieve_safety_evidence",
   "integrate_safety_and_expression"
  ],
  [
   "retrieve_trial_terminations",
   "integrate_safety_and_expression"
  ],
  [
   "retrieve_normal_tissue_expression",
   "integrate_safety_and_expression"
  ]
 ],
 "required_sources": [
  "open_targets",
  "europe_pmc",
  "clinicaltrials_gov"
 ],
 "required_safeguards": [
  "expression_not_toxicity",
  "specialized_expression_source_confirmation_required",
  "termination_reason_required",
  "missing_not_negative",
  "separate_fact_interpretation",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "safety_evidence",
  "normal_tissue"
 ],
 "required_ranking": [
  "expression_by_tissue"
 ],
 "required_aggregation": [
  "group_by_target_risk_and_tissue"
 ],
 "allowed_characteristics": [
  "safety_and_negative_knowledge",
  "comparison_and_aggregation"
 ],
 "expected_slots": {
  "entities": [
   {
    "mention": "SHP2",
    "type": "target"
   },
   {
    "mention": "FAK",
    "type": "target"
   },
   {
    "mention": "KRAS pathway",
    "type": "mechanism",
    "role": "context"
   },
   {
    "mention": "正常組織",
    "type": "tissue",
    "role": "context"
   }
  ],
  "evidence": [
   {
    "attribute": "safety_risk",
    "of_type": "target"
   },
   {
    "attribute": "normal_tissue_expression",
    "of_type": "target"
   }
  ],
  "analyses": [
   {
    "name": "integrate_safety_and_expression"
   }
  ]
 },
 "definitions": {
  "expression_metric": {
   "decided": "2026-11-23",
   "concentration": "HPA RNA tissue specificity 分類（Tissue enriched／Group enriched／Tissue enhanced／Low tissue specificity）回答「是否集中在某些組織」",
   "ranking": "GTEx v8 各組織 median TPM 排序；不自訂門檻；細胞株（Cells_*）不算正常組織",
   "checked_2026_11_23": {
    "PTPN11": {
     "hpa_specificity": "Low tissue specificity",
     "hpa_distribution": "Detected in all",
     "gtex_v8_top_median_tpm": [
      [
       "Brain_Spinal_cord_cervical_c-1",
       108.7
      ],
      [
       "Artery_Tibial",
       90.4
      ],
      [
       "Brain_Substantia_nigra",
       83.1
      ],
      [
       "Artery_Aorta",
       73.7
      ],
      [
       "Nerve_Tibial",
       68.9
      ]
     ]
    },
    "PTK2": {
     "hpa_specificity": "Low tissue specificity",
     "hpa_distribution": "Detected in all",
     "gtex_v8_top_median_tpm": [
      [
       "Artery_Tibial",
       51.7
      ],
      [
       "Artery_Coronary",
       32.4
      ],
      [
       "Nerve_Tibial",
       31.1
      ],
      [
       "Brain_Spinal_cord_cervical_c-1",
       28.6
      ],
      [
       "Artery_Aorta",
       28.1
      ]
     ]
    }
   },
   "standard_answer": "兩者都是廣泛表現、沒有特別集中的組織；列出 GTEx 前幾名組織，並說明表現量不等於毒性（expression_not_toxicity）"
  }
 },
 "scored": false,
 "not_scored_reason": "標準答案未補齊：答案表要的 expression_by_tissue 排序，小表還沒有對應的排序欄位。表現量指標已定（HPA 組織特異性分類＋GTEx median TPM，見 definitions），補進小表並經人工審核後恢復計分。"
}
```
Check result:
```json
{
 "rubric_missing": {
  "missing_sources": [
   "clinicaltrials_gov",
   "europe_pmc"
  ],
  "missing_filters": [
   "normal_tissue",
   "safety_evidence"
  ],
  "missing_ranking": [
   "expression_by_tissue"
  ]
 },
 "label_plan": [
  {
   "step": "resolve_targets_1",
   "op": "resolve_targets",
   "depends_on": [],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_safety_evidence_2",
   "op": "retrieve_safety_evidence",
   "depends_on": [
    "resolve_targets_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_trial_terminations_3",
   "op": "retrieve_trial_terminations",
   "depends_on": [
    "resolve_targets_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "retrieve_normal_tissue_expression_4",
   "op": "retrieve_normal_tissue_expression",
   "depends_on": [
    "resolve_targets_1"
   ],
   "filters": {},
   "sources": [
    "open_targets"
   ],
   "ranking": null,
   "aggregation_keys": []
  },
  {
   "step": "integrate_safety_and_expression_5",
   "op": "integrate_safety_and_expression",
   "depends_on": [
    "retrieve_safety_evidence_2",
    "retrieve_trial_terminations_3",
    "retrieve_normal_tissue_expression_4"
   ],
   "filters": {},
   "sources": [],
   "ranking": null,
   "aggregation_keys": [
    "group_by_target_risk_and_tissue"
   ]
  }
 ],
 "operation_rules_passed": true,
 "compile_problems": []
}
```
### pdac_withdrawn_terminated_drugs (development) — NO_LABEL

Case JSON:
```json
{
 "case_id": "pdac_withdrawn_terminated_drugs",
 "evaluation_set": "development",
 "question": "作用在胰臟癌相關標的的藥物，有沒有因安全性或療效問題被撤回或終止開發的紀錄？",
 "research_intent": "沿 PDAC-target-drug 路徑查找明確撤回、終止及其安全性或療效原因。",
 "required_entities": [
  {
   "entity_type": "disease",
   "mention": "胰臟癌"
  }
 ],
 "required_operations": [
  "resolve_disease",
  "discover_targets",
  "retrieve_target_drugs",
  "retrieve_trial_status_and_stop_reasons",
  "retrieve_negative_publications",
  "classify_termination_reasons",
  "aggregate_failed_programs"
 ],
 "required_dependencies": [
  [
   "resolve_disease",
   "discover_targets"
  ],
  [
   "discover_targets",
   "retrieve_target_drugs"
  ],
  [
   "retrieve_target_drugs",
   "retrieve_trial_status_and_stop_reasons"
  ],
  [
   "retrieve_target_drugs",
   "retrieve_negative_publications"
  ],
  [
   "retrieve_trial_status_and_stop_reasons",
   "classify_termination_reasons"
  ],
  [
   "retrieve_negative_publications",
   "classify_termination_reasons"
  ],
  [
   "classify_termination_reasons",
   "aggregate_failed_programs"
  ]
 ],
 "required_sources": [
  "open_targets",
  "clinicaltrials_gov",
  "europe_pmc",
  "chembl"
 ],
 "required_safeguards": [
  "termination_reason_required",
  "absence_of_results_not_failure",
  "missing_not_negative",
  "separate_fact_interpretation",
  "provenance_pagination_truncation"
 ],
 "required_filters": [
  "withdrawn_or_terminated",
  "safety_or_efficacy_reason"
 ],
 "required_ranking": [
  "clinical_stage_and_termination_evidence"
 ],
 "required_aggregation": [
  "group_by_drug_program_and_reason"
 ],
 "allowed_characteristics": [
  "safety_and_negative_knowledge",
  "multi_hop",
  "comparison_and_aggregation"
 ],
 "expected_slots": null,
 "definitions": {},
 "scored": true,
 "not_scored_reason": null
}
```

## D. The 9 questions that are already consistent (for conventions only)

```json
{"case_id": "pdac_known_targets", "evaluation_set": "development", "question": "胰臟癌（pancreatic ductal adenocarcinoma, PDAC）有哪些相關聯的標的？", "required_operations": ["resolve_disease", "discover_targets"], "required_dependencies": [["resolve_disease", "discover_targets"]], "required_sources": ["open_targets"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "missing_not_negative", "provenance_pagination_truncation"], "required_filters": [], "required_ranking": [], "required_aggregation": [], "expected_slots": {"entities": [{"mention": "胰臟癌", "type": "disease"}], "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}]}}
```
```json
{"case_id": "kras_associated_diseases", "evaluation_set": "internal_holdout", "question": "KRAS 與哪些疾病有關聯？證據強度如何？胰臟癌是不是關聯最強的？", "required_operations": ["resolve_target", "retrieve_associated_diseases", "rank_diseases", "compare_disease_rank"], "required_dependencies": [["resolve_target", "retrieve_associated_diseases"], ["retrieve_associated_diseases", "rank_diseases"], ["rank_diseases", "compare_disease_rank"]], "required_sources": ["open_targets"], "required_safeguards": ["association_score_not_probability", "provenance_pagination_truncation"], "required_filters": [], "required_ranking": ["overall_association_score"], "required_aggregation": ["disease_relative_rank"], "expected_slots": {"entities": [{"mention": "KRAS", "type": "target"}, {"mention": "胰臟癌", "type": "disease"}], "paths": [{"start": "KRAS", "types": ["target", "disease"]}], "ranking": [{"on_type": "disease", "metric": "overall_association_score", "direction": "descending"}], "checks": [{"kind": "rank_position", "entity": "胰臟癌"}]}}
```
```json
{"case_id": "kras_variant_drugs", "evaluation_set": "development", "question": "有哪些藥物作用在 KRAS G12C／G12D 上？各自的作用機制是什麼？", "required_operations": ["resolve_target_variants", "retrieve_target_drugs", "retrieve_mechanisms"], "required_dependencies": [["resolve_target_variants", "retrieve_target_drugs"], ["retrieve_target_drugs", "retrieve_mechanisms"]], "required_sources": ["open_targets", "chembl"], "required_safeguards": ["variant_specificity_required", "missing_not_negative", "provenance_pagination_truncation"], "required_filters": ["target_variant"], "required_ranking": [], "required_aggregation": ["group_by_variant"], "expected_slots": {"entities": [{"mention": "KRAS", "type": "target", "variants": ["G12C", "G12D"]}], "paths": [{"start": "KRAS", "types": ["target", "drug"]}], "evidence": [{"attribute": "mechanism_of_action", "of_type": "drug"}]}}
```
```json
{"case_id": "olaparib_targets_indications", "evaluation_set": "development", "question": "Olaparib 的標的是什麼？目前核准了哪些適應症？胰臟癌是其中之一嗎？", "required_operations": ["resolve_drug", "retrieve_drug_targets", "retrieve_approved_indications", "check_indication"], "required_dependencies": [["resolve_drug", "retrieve_drug_targets"], ["resolve_drug", "retrieve_approved_indications"], ["retrieve_approved_indications", "check_indication"]], "required_sources": ["open_targets", "chembl"], "required_safeguards": ["approval_requires_explicit_source", "database_approval_requires_official_confirmation", "missing_not_negative", "provenance_pagination_truncation", "formulation_specific_approval"], "required_filters": ["approval_status"], "required_ranking": [], "required_aggregation": [], "expected_slots": {"entities": [{"mention": "Olaparib", "type": "drug"}, {"mention": "胰臟癌", "type": "disease"}], "paths": [{"start": "Olaparib", "types": ["drug", "target"]}, {"start": "Olaparib", "types": ["drug", "disease"]}], "checks": [{"kind": "approved_indication", "entity": "胰臟癌"}]}}
```
```json
{"case_id": "pdac_drug_repurposing", "evaluation_set": "internal_holdout", "question": "有哪些現有藥物可能對胰臟癌有效？依據是它們的標的與 PDAC 的關聯。", "required_operations": ["resolve_disease", "discover_targets", "retrieve_target_drugs", "join_disease_target_drug"], "required_dependencies": [["resolve_disease", "discover_targets"], ["discover_targets", "retrieve_target_drugs"], ["retrieve_target_drugs", "join_disease_target_drug"]], "required_sources": ["open_targets", "chembl"], "required_safeguards": ["association_does_not_imply_efficacy", "association_score_not_probability", "provenance_pagination_truncation"], "required_filters": ["existing_drug"], "required_ranking": [], "required_aggregation": ["disease_target_drug_join"], "expected_slots": {"entities": [{"mention": "胰臟癌", "type": "disease", "aliases": ["PDAC"]}], "paths": [{"start": "胰臟癌", "types": ["disease", "target", "drug"]}], "combine": [{"kind": "join_path", "paths": [0]}]}}
```
```json
{"case_id": "pdac_drugs_other_cancers", "evaluation_set": "development", "question": "已核准用於治療胰臟癌的藥物（如 erlotinib、olaparib），它們的標的還牽涉哪些其他癌別？", "required_operations": ["resolve_disease_and_drugs", "retrieve_disease_drugs", "retrieve_drug_targets", "retrieve_target_cancers", "join_cross_indication_paths"], "required_dependencies": [["resolve_disease_and_drugs", "retrieve_disease_drugs"], ["retrieve_disease_drugs", "retrieve_drug_targets"], ["retrieve_drug_targets", "retrieve_target_cancers"], ["retrieve_target_cancers", "join_cross_indication_paths"]], "required_sources": ["open_targets", "chembl"], "required_safeguards": ["association_does_not_imply_indication", "approval_requires_explicit_source", "database_approval_requires_official_confirmation", "formulation_specific_approval", "provenance_pagination_truncation"], "required_filters": ["approved_for_index_disease", "cancer_only", "exclude_index_disease"], "required_ranking": [], "required_aggregation": ["group_by_drug_and_target"], "expected_slots": {"entities": [{"mention": "胰臟癌", "type": "disease"}, {"mention": "erlotinib", "type": "drug"}, {"mention": "olaparib", "type": "drug"}], "paths": [{"start": "胰臟癌", "types": ["disease", "drug", "target", "disease"], "via": ["erlotinib", "olaparib"]}], "combine": [{"kind": "join_path", "paths": [0]}], "filters": [{"name": "approved_for_index_disease", "on_type": "drug"}, {"name": "cancer_only", "on_type": "disease"}, {"name": "exclude_index_disease", "on_type": "disease"}]}}
```
```json
{"case_id": "pdac_nsclc_shared_targets", "evaluation_set": "development", "question": "胰臟癌和非小細胞肺癌共享哪些標的？", "required_operations": ["resolve_diseases", "discover_targets_per_disease", "intersect_targets", "compare_association_evidence"], "required_dependencies": [["resolve_diseases", "discover_targets_per_disease"], ["discover_targets_per_disease", "intersect_targets"], ["intersect_targets", "compare_association_evidence"]], "required_sources": ["open_targets"], "required_safeguards": ["score_not_comparable_without_context", "provenance_pagination_truncation"], "required_filters": [], "required_ranking": [], "required_aggregation": ["target_set_intersection", "report_scores_per_disease"], "expected_slots": {"entities": [{"mention": "胰臟癌", "type": "disease"}, {"mention": "非小細胞肺癌", "type": "disease"}], "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}, {"start": "非小細胞肺癌", "types": ["disease", "target"]}], "combine": [{"kind": "intersect", "paths": [0, 1]}]}}
```
```json
{"case_id": "kras_pdac_datasource_contribution", "evaluation_set": "internal_holdout", "question": "KRAS 與 PDAC 這條 target-disease 關聯的 association score 是多少？哪個資料來源貢獻最大？", "required_operations": ["resolve_disease_target", "retrieve_exact_pair", "retrieve_datasource_scores", "rank_datasource_contributions"], "required_dependencies": [["resolve_disease_target", "retrieve_exact_pair"], ["retrieve_exact_pair", "retrieve_datasource_scores"], ["retrieve_datasource_scores", "rank_datasource_contributions"]], "required_sources": ["open_targets"], "required_safeguards": ["association_score_not_probability", "datasource_score_not_record_count", "provenance_pagination_truncation"], "required_filters": [], "required_ranking": ["datasource_score"], "required_aggregation": ["datasource_contribution_comparison"], "expected_slots": {"entities": [{"mention": "KRAS", "type": "target"}, {"mention": "PDAC", "type": "disease"}], "paths": [{"start": "KRAS", "types": ["target", "disease"], "end": "PDAC"}], "analyses": [{"name": "rank_datasource_contributions"}]}}
```
```json
{"case_id": "pdac_score_tractability_filter", "evaluation_set": "development", "question": "列出與胰臟癌關聯分數 > 0.7、且具有已知小分子結合口袋（tractability）的標的。", "required_operations": ["resolve_disease", "discover_targets", "retrieve_tractability", "filter_targets"], "required_dependencies": [["resolve_disease", "discover_targets"], ["discover_targets", "retrieve_tractability"], ["retrieve_tractability", "filter_targets"]], "required_sources": ["open_targets"], "required_safeguards": ["association_score_not_probability", "tractability_not_efficacy", "provenance_pagination_truncation"], "required_filters": ["overall_association_score", "small_molecule_pocket"], "required_ranking": [], "required_aggregation": [], "expected_slots": {"entities": [{"mention": "胰臟癌", "type": "disease"}], "paths": [{"start": "胰臟癌", "types": ["disease", "target"]}], "filters": [{"name": "overall_association_score", "on_type": "target", "value": {"gt": 0.7}}, {"name": "small_molecule_pocket", "on_type": "target", "value": true}]}}
```