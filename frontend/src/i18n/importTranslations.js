const labels = {
    open_cta: ['AI 智能录入 / 导入 CSV', 'Smart import / CSV'],
    title: ['AI 智能录入持仓与现金', 'Smart holdings & cash import'],
    subtitle: [
        '上传家庭多月资产明细 CSV 或粘贴文本，系统自动匹配官方基金代码并按渠道汇总，经你二次确认后才会写入。',
        'Upload a multi-month asset ledger CSV or paste holdings text. Fund codes are verified against the official catalog and only saved after your confirmation.'
    ],
    close: ['关闭导入窗口', 'Close import modal'],
    tab_csv: ['上传 CSV 文件', 'Upload CSV file'],
    tab_text: ['粘贴文本 / 表格', 'Paste text / table'],
    file_label: ['选择 CSV 资产明细文件（自动兼容 UTF-8 / GBK 中文编码）', 'Choose CSV file (auto-detects UTF-8 / GBK)'],
    file_selected: ['已读取文件：{name}', 'Loaded file: {name}'],
    text_label: ['粘贴持仓文本或表格（如支付宝、微信、记账 App 复制内容）', 'Paste holdings text or table (e.g. from Alipay, WeChat, or spreadsheet)'],
    text_placeholder: ['例如：支付宝 博时黄金ETF联接C 50000元，余额宝 100000元…', 'Example: Alipay Bosera Gold ETF Feeder C 50000, Yu\'ebao 100000...'],
    use_ai_label: ['启用已配置的 AI 辅助识别（自由文本抽取 / CSV 模糊项消歧）', 'Use configured AI assist (free-text extraction / ambiguous CSV hints)'],
    ai_privacy_note: [
        '隐私保护：解析结构化 CSV 时，仅向模型发送模糊项的名称、分类、渠道与候选列表，绝不发送金额；自由文本抽取仅在您点击解析后单次发送。未配置 API 时 CSV 上传仍可 100% 本地离线解析。',
        'Privacy: For structured CSVs, only ambiguous row names, categories, channels, and verified candidates are sent (never amounts). CSV upload works 100% offline without an API key.'
    ],
    provider_label: ['AI 供应商', 'AI provider'],
    parse_btn: ['开始智能解析', 'Parse & preview'],
    parsing_btn: ['正在解析与匹配基金目录…', 'Parsing & matching catalog…'],
    back_btn: ['返回重新上传', 'Back to input'],
    month_label: ['导入月份列', 'Snapshot month'],
    roles_label: ['家庭角色筛选', 'Household roles'],
    kpi_funds: ['风险基金合计', 'Risk funds'],
    kpi_risk_free: ['货币基金 (RiskFree)', 'RiskFree sleeve'],
    kpi_cash: ['现金 (Cash)', 'Cash total'],
    kpi_excluded: ['已排除项', 'Excluded'],
    kpi_needs_review: ['待人工核对', 'Needs review'],
    review_notice: [
        '请先核对全部高亮的「待人工核对」条目（选定真实基金代码或改选现金/排除），再确认写入。',
        'Resolve all highlighted "Needs review" items (select a verified fund code or change bucket) before confirming.'
    ],
    ai_status_applied: ['AI 已辅助完成识别/消歧，所有代码均已通过官方目录核验，请二次确认。', 'AI assist applied; all fund codes are catalog-verified. Please review before saving.'],
    ai_status_unconfigured: ['当前未配置 AI API，已使用纯本地确定性规则与官方基金目录完成解析。', 'No AI API configured; parsed locally using deterministic rules and the fund catalog.'],
    ai_status_failed: ['AI 辅助暂时不可用，已自动回退为本地确定性解析结果。', 'AI assist unavailable; fell back to local deterministic parsing.'],
    catalog_offline_warn: ['当前无法连接官方基金目录，仅按工作台已有基金池匹配；可手动核对或稍后重试。', 'Official fund catalog unavailable; matched against your existing workbench pool only.'],
    bucket_fund: ['风险基金', 'Risk fund'],
    bucket_risk_free: ['货币基金 (RiskFree)', 'Money market (RiskFree)'],
    bucket_cash: ['现金 (Cash)', 'Cash'],
    bucket_exclude: ['忽略排除', 'Exclude'],
    in_pool_badge: ['已在基金池', 'In pool'],
    new_fund_badge: ['池外新基金', 'New fund'],
    add_to_pool_label: ['同步加入基金池', 'Add to fund pool'],
    select_candidate: ['请选择已核验的真实基金代码…', 'Select a verified fund code…'],
    search_placeholder: ['搜索 6 位代码或基金简称…', 'Search 6-digit code or fund name…'],
    search_btn: ['检索', 'Search'],
    search_empty: ['未找到匹配基金', 'No matching funds found'],
    change_code_btn: ['更换代码', 'Change code'],
    sources_toggle: ['展开来源明细（合并自 {count} 条记录）', 'Source rows ({count} merged)'],
    prev_amount: ['原值 {prev} → 新值 {next}', 'Was {prev} → Now {next}'],
    warn_truncated_name_check_share_class: ['名称被截断，请核对 A/C 份额类别', 'Name appears truncated — verify A/C share class'],
    warn_ambiguous_share_class: ['未注明份额后缀（A/C 类），请确认对应代码', 'Share class (A/C) omitted — confirm exact code'],
    warn_ambiguous_fund_match: ['存在多个相近候选基金，请人工确认', 'Multiple close candidates — please confirm'],
    warn_fund_not_found_in_catalog: ['目录未直接匹配，请手动检索代码或改选分类', 'Not matched in catalog — search code or change bucket'],
    ai_hint_prefix: ['AI 建议（{confidence}）：', 'AI hint ({confidence}): '],
    excluded_drawer_toggle: ['查看默认排除项（{count} 项，如公积金 / 0 元历史行）', 'View excluded items ({count}, e.g. housing fund / zero balance)'],
    unmatched_title: ['以下现有非零持仓未出现在本次导入文件中', 'Existing non-zero holdings not found in this import'],
    unmatched_desc: ['为防止误清零，默认保留原有金额；如确认已清仓，可切换为清零。', 'Kept as-is by default to prevent accidental wipe; switch to zero if already sold.'],
    unmatched_keep: ['保留原值 {amount}', 'Keep {amount}'],
    unmatched_zero: ['清零为 ¥0', 'Set to ¥0'],
    target_protect_notice: [
        '安全保护：新勾选加入基金池的基金将记录持仓，但不会自动修改您已确认的长期目标；如需纳入长期目标，请前往「调整长期目标」显式确认。',
        'Target protection: Newly added funds will be recorded in holdings without altering your confirmed long-term target. Visit Adjust Goal to update targets explicitly.'
    ],
    update_cash_toggle: ['同时用汇总现金 {amount} 更新「现有现金」', 'Also update Current Cash to {amount}'],
    confirm_btn: ['确认写入持仓与现金', 'Confirm & apply holdings'],
    confirm_blocked_btn: ['尚有 {count} 项待人工核对', '{count} item(s) still need review'],
    empty_error: ['请先上传 CSV 文件或粘贴持仓内容。', 'Please upload a CSV file or paste holdings text first.'],
    parse_error: ['解析失败，请检查文件格式或启用 AI 辅助解析自由文本。', 'Parsing failed. Check file format or enable AI assist for free-form text.'],
    applied_banner: ['已按你的二次确认更新 {funds} 只基金持仓{cashNote}。', 'Updated {funds} fund holding(s){cashNote} after your confirmation.'],
    applied_cash_note: ['及现有现金', ' and current cash']
};

export const importTranslations = Object.fromEntries(['zh', 'en'].map((language, index) => [
    language, Object.fromEntries(Object.entries(labels).map(([key, pair]) => ['import_' + key, pair[index]]))
]));
